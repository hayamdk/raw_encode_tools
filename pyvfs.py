import os
import time
import threading
import queue
import subprocess
import tempfile
import argparse
from collections import namedtuple

from ctypes import *
from ctypes.wintypes import *

argparser = argparse.ArgumentParser()

#tempfile_on_memory = False
tempfile_on_memory = True


# e.g. 13900K
THREAD_AFFINITIES_RPL_8P16E = [
	(0xAAAA, 1),
	(0x5555, 1),
	(0xF0000, 1),
	(0xF00000, 1),
	(0xF000000, 1),
	(0xF0000000, 1),
]

# e.g. Ryzen 5900X
THREAD_AFFINITIES_RYZEN_2D12C = [
	(0xAAA, 1),
	(0x555, 1),
	(0xAAA000, 1),
	(0x555000, 1),
]

# e.g. Ryzen 5700G
THREAD_AFFINITIES_RYZEN_1D8C = [
	(0xAAAA, 1),
	(0x5555, 1),
]

THREAD_AFFINITIES_LIST = {
	"default": None,
	"rpl_8p16e": THREAD_AFFINITIES_RPL_8P16E,
	"zen_2d12c": THREAD_AFFINITIES_RYZEN_2D12C,
	"zen_1d8c": THREAD_AFFINITIES_RYZEN_1D8C,
}

RTPATH_DEF = r'C:\Program Files\RawTherapee\5.12\rawtherapee-cli.exe'

argparser.add_argument("--rawdir", required=True)
argparser.add_argument("--pp3file", required=True)
argparser.add_argument("--mountpoint", required=True)
argparser.add_argument("--logfile", default=None)
argparser.add_argument("--n_cache_frames", type=int, default=16)
argparser.add_argument("--dokan_timeout", type=int, default=300)
argparser.add_argument("--use_16bit", action='store_true', default=False)
argparser.add_argument("--rt_path", default=RTPATH_DEF)
argparser.add_argument("--thread_mode", default="default", choices=THREAD_AFFINITIES_LIST.keys())

args = argparser.parse_args()

THREAD_AFFINITIES = THREAD_AFFINITIES_LIST[args.thread_mode]

RTPATH = args.rt_path

if args.use_16bit:
	RTOPT = ["-t", "-b16"]
else:
	RTOPT = ["-t", "-b8"]

MOUNT_POINT = args.mountpoint
CACHE_SIZE = args.n_cache_frames
EXT = ".tif"
RAW_EXT = ".dng"
PREFETCH_SIZE = int(0.67 * CACHE_SIZE)
DOKAN_TIMEOUE_SEC = args.dokan_timeout

COPY_CHUNK_SIZE = 1024*1024*8

ctypes.windll.kernel32.SetFilePointerEx.argtypes = [HANDLE, LARGE_INTEGER, PLARGE_INTEGER, DWORD]
ctypes.windll.kernel32.CreateFileW.argtypes = [LPCWSTR, DWORD, DWORD, LPVOID, DWORD, DWORD, HANDLE]
ctypes.windll.kernel32.CreateFileW.restype = HANDLE
ctypes.windll.kernel32.ReadFile.argtypes = [HANDLE, LPVOID, DWORD, LPDWORD, LPVOID]
ctypes.windll.kernel32.ReadFile.restype = BOOL

VOLUME_SECURITY_DESCRIPTOR_MAX_SIZE = 1024 * 16
DOKAN_VERSION = 221
DOKAN_SUCCESS = 0

DOKAN_CALLBACK = ctypes.CFUNCTYPE
NTSTATUS = LONG
ULONG64 = c_uint64
LONGLONG = c_int64
UCHAR = c_ubyte
ACCESS_MASK = DWORD
PVOID = LPVOID

STATUS_SUCCESS = 0
INVALID_HANDLE_VALUE = c_void_p(-1).value
FILE_BEGIN = 0
ERROR_FILE_NOT_FOUND = 2
ERROR_ACCESS_DENIED = 5
ERROR_INVALID_HANDLE = 6
ERROR_HANDLE_EOF = 38
ERROR_BAD_ARGUMENTS = 160
WAIT_TIMEOUT = 258
GENERIC_READ = 0x80000000
FILE_SHARE_READ = 1
OPEN_EXISTING = 3

class DOKAN_OPTIONS(Structure):
	_fields_ = [
		("Version", USHORT),
		("SingleThread", BOOLEAN),
		("Options", ULONG),
		("GlobalContext", ULONG64),
		("MountPoint", LPCWSTR),
		("UNCName", LPCWSTR),
		("Timeout", ULONG),
		("AllocationUnitSize", ULONG),
		("SectorSize", ULONG),
		("VolumeSecurityDescriptorLength", ULONG),
		("VolumeSecurityDescriptor", c_char * VOLUME_SECURITY_DESCRIPTOR_MAX_SIZE)
	]

class DOKAN_FILE_INFO(ctypes.Structure):
	_fields_ = [
		('Context', ULONG64),
		('DokanContext', ULONG64),
		('DokanOptions', POINTER(DOKAN_OPTIONS)),
		('ProcessingContext', PVOID),
		('ProcessId', ULONG),
		('IsDirectory', UCHAR),
		('DeleteOnClose', UCHAR),
		('PagingIo', UCHAR),
		('SynchronousIo', UCHAR),
		('Nocache', UCHAR),
		('WriteToEndOfFile', UCHAR)
	]

PDOKAN_FILE_INFO = POINTER(DOKAN_FILE_INFO)

class FILETIME(ctypes.Structure):
	_fields_ = [
		("dwLowDateTime", DWORD),
		("dwHighDateTime", DWORD)
	]

class BY_HANDLE_FILE_INFORMATION(ctypes.Structure):
	_fields_ = [
		('dwFileAttributes', DWORD),
		('ftCreationTime', FILETIME),
		('ftLastAccessTime', FILETIME),
		('ftLastWriteTime', FILETIME),
		('dwVolumeSerialNumber', DWORD),
		('nFileSizeHigh', DWORD),
		('nFileSizeLow', DWORD),
		('nNumberOfLinks', DWORD),
		('nFileIndexHigh', DWORD),
		('nFileIndexLow', DWORD)
	]

LPBY_HANDLE_FILE_INFORMATION = POINTER(BY_HANDLE_FILE_INFORMATION)


class OVERLAPPED(ctypes.Structure):
	_fields_ = [('Internal', LPVOID),
		('InternalHigh', LPVOID),
		('Offset', DWORD),
		('OffsetHigh', DWORD),
		('Pointer', LPVOID),
		('hEvent', HANDLE),
	]

class DOKAN_IO_SECURITY_CONTEXT(ctypes.Structure):
	pass

PFillFindData = ctypes.WINFUNCTYPE(INT, PWIN32_FIND_DATAW, POINTER(DOKAN_FILE_INFO))

ZW_CREATE_FILE = DOKAN_CALLBACK(NTSTATUS, LPCWSTR, POINTER(DOKAN_IO_SECURITY_CONTEXT), ACCESS_MASK, ULONG, ULONG, ULONG, ULONG, PDOKAN_FILE_INFO)
CLOSE_FILE = DOKAN_CALLBACK(NTSTATUS, LPCWSTR, PDOKAN_FILE_INFO)
READ_FILE = DOKAN_CALLBACK(NTSTATUS, LPCWSTR, LPVOID, DWORD, LPDWORD, LONGLONG, PDOKAN_FILE_INFO)
WRITE_FILE = DOKAN_CALLBACK(NTSTATUS, LPCWSTR, LPCVOID, DWORD, LPDWORD, LONGLONG, PDOKAN_FILE_INFO)
GET_FILE_INFORMATION = DOKAN_CALLBACK(NTSTATUS, LPCWSTR, LPBY_HANDLE_FILE_INFORMATION, PDOKAN_FILE_INFO)
FIND_FILES = DOKAN_CALLBACK(NTSTATUS, LPCWSTR, PFillFindData, PDOKAN_FILE_INFO)

class DOKAN_OPERATIONS(Structure):
	_fields_ = [
		("ZwCreateFile", ZW_CREATE_FILE),
		("Cleanup", PVOID),
		("CloseFile", CLOSE_FILE),
		("ReadFile", READ_FILE),
		("WriteFile", WRITE_FILE),
		("FlushFileBuffers", PVOID),
		("GetFileInformation", GET_FILE_INFORMATION),
		("FindFiles", FIND_FILES),
		("FindFilesWithPattern", PVOID),
		("SetFileAttributes", PVOID),
		("SetFileTime", PVOID),
		("DeleteFile", PVOID),
		("DeleteDirectory", PVOID),
		("MoveFile", PVOID),
		("SetEndOfFile", PVOID),
		("SetAllocationSize", PVOID),
		("LockFile", PVOID),
		("UnlockFile", PVOID),
		("GetDiskFreeSpace", PVOID),
		("GetVolumeInformation", PVOID),
		("Mounted", PVOID),
		("Unmounted", PVOID),
		("GetFileSecurity", PVOID),
		("SetFileSecurity", PVOID),
		("FindStreams", PVOID),
	]

py_dokan_context_dict = {}
raw_cache_data_table = {}

class PyDokanContextRawCache():
	def __init__(self, filename_base_l):
		self.raw_cache_mode = True
		self.writer_mode = False
		
		#assert not
		if filename_base_l not in raw_cache_data_table:
			raise
		
		self.cache_data = raw_cache_data_table[filename_base_l]
		self.cache_data.opencount += 1
	
	def get_cache(self):
		return self.cache_data
	
	def close(self):
		self.cache_data.opencount -= 1

class PyDokanContext():
	def __init__(self, filename_base_l, writer_mode=False):
		self.raw_cache_mode = False
		self.writer_mode = writer_mode
		
		self.frame = framelist_inv[filename_base_l]
		self.opened = False
		self.cache_data = None
		self.res_queue = queue.Queue(1)
	
	def get_cache(self):
		if not self.opened:
			self.opened = True
			
			if self.writer_mode:
				request = ("open_writer", self.res_queue, self.frame)
			else:
				request = ("open", self.res_queue, self.frame)
			
			image_request_queue.put(request)
			
			while True:
				if exitflag:
					break
				try:
					res = self.res_queue.get(timeout=0.5)
					
					if res is None:
						debuglog("res_queue.get() returned None: frame=", self.frame, "      ")
					
					self.cache_data = res
					break
				except queue.Empty:
					if self.writer_mode:
						debuglog("get_cache timeout(w): frame=", self.frame, "      ")
					else:
						debuglog("get_cache timeout(r): frame=", self.frame, "      ")
					continue
			
		return self.cache_data
	
	def close(self):
		if self.cache_data is not None:
			if self.writer_mode:
				request = ("close_writer", None, self.frame)
			else:
				request = ("close", None, self.frame)
			
			image_request_queue.put(request)

INITIAL_CACHE_BUFFER_SIZE = 1024*1024

class PyFileCacheData():
	def __init__(self, bufsize=None):
		self.bufsize = bufsize
		if bufsize is None:
			self.buf = (ctypes.c_uint8 * INITIAL_CACHE_BUFFER_SIZE)()
		else:
			self.buf = (ctypes.c_uint8 * bufsize)()
		
		self.open_new()
	
	def open_new(self):
		self.filesize = 0
	
	def from_file(self, filepath):
		self.open_new()
		
		handle = ctypes.windll.kernel32.CreateFileW(filepath, GENERIC_READ, FILE_SHARE_READ, None, OPEN_EXISTING, 0, None)
		if handle == INVALID_HANDLE_VALUE:
			error = ctypes.GetLastError()
			debuglog("CreateFile: error=", error)
			raise
		
		while True:
			if ctypes.sizeof(self.buf) < self.filesize + COPY_CHUNK_SIZE:
				ctypes.resize(self.buf, self.filesize + COPY_CHUNK_SIZE)
			
			readlen = DWORD()
			overlap = OVERLAPPED()
			ctypes.memset(pointer(overlap), 0, sizeof(OVERLAPPED))
			overlap.Offset = self.filesize & 0xFFFFFFFF
			overlap.OffsetHigh = (self.filesize >> 32) & 0xFFFFFFFF
			
			if not ctypes.windll.kernel32.ReadFile(handle, ctypes.addressof(self.buf) + self.filesize, COPY_CHUNK_SIZE, ctypes.byref(readlen), pointer(overlap)):
				error = ctypes.GetLastError()
				debuglog("ReadFile: error=", error)
				raise
			
			self.filesize += readlen.value
			if readlen.value < COPY_CHUNK_SIZE:
				break
			
		ctypes.windll.kernel32.CloseHandle(handle)
	
	def write_to_mem(self, offset, write_size, in_buffer):
		if self.filesize < offset + write_size:
			#print("write_to_mem: increase filesize: ", self.filesize, "->", offset + write_size)
			self.filesize = offset + write_size
		
		if self.filesize > ctypes.sizeof(self.buf):
			#print("write_to_mem: resize buffer: ", ctypes.sizeof(self.buf), "->", self.filesize)
			ctypes.resize(self.buf, self.filesize)
		
		ctypes.memmove(ctypes.addressof(self.buf) + offset, in_buffer, write_size)
	
	def read_from_mem(self, offset, read_size, out_buffer):
		if offset + read_size > self.filesize:
			read_size = self.filesize - offset
		
		#print("read_from_mem", offset, read_size, self.filesize)
		
		if read_size > 0:
			ctypes.memmove(out_buffer, ctypes.addressof(self.buf) + offset, read_size)
		
		return read_size


@ZW_CREATE_FILE
def create_file(FileName, SecurityContext, DesiredAccess, FileAttributes, ShareAccess, CreateDisposition, CreateOptions, DokanFileInfo):
	DokanFileInfo.contents.Context = 0
	
	if DokanFileInfo.contents.IsDirectory:
		debuglog("create_file(d):", FileName, DesiredAccess)
		if FileName == "\\":
			return STATUS_SUCCESS
	else:
		debuglog("create_file(f):", FileName, DesiredAccess)
		if FileName[0] == "\\":
			filename = FileName[1:]
			filename_base, ext = os.path.splitext(filename)
			filename_base, ext2 = os.path.splitext(filename_base)
			filename_base_l = filename_base.lower()
			
			if filename_base_l in raw_file_list and ext2.lower() == "" and ext.lower() == EXT.lower():
				# 実際にReadが行われるまでは何もしない
				py_context = PyDokanContext(filename_base_l)
			elif filename_base_l in raw_file_list and ext2.lower() == ".write" and ext.lower() == EXT.lower():
				# 書き込みモードの際はすぐにキャッシュをオープン
				py_context = PyDokanContext(filename_base_l, writer_mode=True)
				cache_data = py_context.get_cache()
				if cache_data is None:
					return dokan2.DokanNtStatusFromWin32(ERROR_FILE_NOT_FOUND)
			elif filename_base_l in raw_file_list and ext2.lower() == "" and ext.lower() == RAW_EXT.lower():
				# RAW File cache
				py_context = PyDokanContextRawCache(filename_base_l)
			else:
				return dokan2.DokanNtStatusFromWin32(ERROR_FILE_NOT_FOUND)
			
			py_context_id = id(py_context)
			DokanFileInfo.contents.Context = py_context_id
			py_dokan_context_dict[py_context_id] = py_context
			
			return STATUS_SUCCESS

	return dokan2.DokanNtStatusFromWin32(ERROR_FILE_NOT_FOUND)

@CLOSE_FILE
def close_file(FileName, DokanFileInfo):
	if FileName != "\\":
		debuglog("close_file:", FileName)
	
	if DokanFileInfo.contents.Context != 0:
		py_context_id = DokanFileInfo.contents.Context
		py_context = py_dokan_context_dict[py_context_id]
		del py_dokan_context_dict[py_context_id]
		
		py_context.close()
	
	return STATUS_SUCCESS

@READ_FILE
def read_file(FileName, Buffer, BufferLength, ReadLength, Offset, DokanFileInfo):
	#debuglog("read_file:", FileName, "offset", Offset, "bufferlen", BufferLength)
	
	py_context_id = DokanFileInfo.contents.Context
	if py_context_id != 0:
		py_context = py_dokan_context_dict[py_context_id]
		
		cache_data = py_context.get_cache()
		if cache_data is not None:
			readsize = cache_data.read_from_mem(Offset, BufferLength, Buffer)
			ReadLength.contents.value = readsize
			return STATUS_SUCCESS
	
	return dokan2.DokanNtStatusFromWin32(ERROR_BAD_ARGUMENTS)

@WRITE_FILE
def write_file(FileName, Buffer, NumberOfBytesToWrite, NumberOfBytesWritten, Offset, DokanFileInfo):
	debuglog("write_file:", FileName, "offset", Offset, "writebytes", NumberOfBytesToWrite)
	
	py_context_id = DokanFileInfo.contents.Context
	if py_context_id != 0:
		py_context = py_dokan_context_dict[py_context_id]
		if py_context.writer_mode:
			cache_data = py_context.get_cache()
			if cache_data is not None:
				cache_data.write_to_mem(Offset, NumberOfBytesToWrite, Buffer)
				NumberOfBytesWritten.contents.value = NumberOfBytesToWrite
				return STATUS_SUCCESS
	return dokan2.DokanNtStatusFromWin32(ERROR_BAD_ARGUMENTS)

@GET_FILE_INFORMATION
def get_file_info(FileName, HandleFileInformation, DokanFileInfo):
	debuglog("get_file_info:", FileName)
	ctypes.memset(HandleFileInformation, 0, sizeof(BY_HANDLE_FILE_INFORMATION))
	
	if FileName == "\\":
		#dir root
		HandleFileInformation.contents.dwFileAttributes = 16 #FILE_ATTRIBUTE_DIRECTORY
		return STATUS_SUCCESS
	
	py_context_id = DokanFileInfo.contents.Context
	if py_context_id != 0:
		py_context_id = DokanFileInfo.contents.Context
		py_context = py_dokan_context_dict[py_context_id]
		
		HandleFileInformation.contents.dwFileAttributes = 128 #FILE_ATTRIBUTE_NORMAL
		
		filetime = 116444736000000000 # 1970-01-01
		filetime_high = filetime >> 32
		filetime_low = filetime & 0xFFFFFFFF
		HandleFileInformation.contents.ftCreationTime.dwLowDateTime = filetime_low
		HandleFileInformation.contents.ftCreationTime.dwHighDateTime = filetime_high
		HandleFileInformation.contents.ftLastAccessTime.dwLowDateTime = filetime_low
		HandleFileInformation.contents.ftLastAccessTime.dwHighDateTime = filetime_high
		HandleFileInformation.contents.ftLastWriteTime.dwLowDateTime = filetime_low
		HandleFileInformation.contents.ftLastWriteTime.dwHighDateTime = filetime_high
		
		#if py_context.writer_mode or py_context.raw_cache_mode:
		if py_context.writer_mode:
			cache_data = py_context.get_cache()
			if cache_data is None:
				#assert not
				return dokan2.DokanNtStatusFromWin32(ERROR_BAD_ARGUMENTS)
			HandleFileInformation.contents.nFileSizeLow = cache_data.filesize
		elif py_context.raw_cache_mode:
			HandleFileInformation.contents.nFileSizeLow = py_context.get_cache().filesize
		else:
			HandleFileInformation.contents.nFileSizeLow = frame_filesize
			
		debuglog("get_file_info: size=", HandleFileInformation.contents.nFileSizeLow)
			
		return STATUS_SUCCESS
	return dokan2.DokanNtStatusFromWin32(ERROR_FILE_NOT_FOUND)

@FIND_FILES
def find_files(FileName, FillFindData, DokanFileInfo):
	#debuglog("find_files", FileName)
	
	for fname in raw_file_list.values():
		fileinfo = WIN32_FIND_DATAW()
		ctypes.memset(ctypes.byref(fileinfo), 0, sizeof(WIN32_FIND_DATAW))
		fileinfo.cFileName = fname + EXT
		fileinfo.nFileSizeLow = frame_filesize
		
		FillFindData(byref(fileinfo), DokanFileInfo)
	
	for fname in raw_cache_data_table.keys():
		cache_data = raw_cache_data_table[fname]
		fileinfo = WIN32_FIND_DATAW()
		ctypes.memset(ctypes.byref(fileinfo), 0, sizeof(WIN32_FIND_DATAW))
		fileinfo.cFileName = fname + RAW_EXT
		fileinfo.nFileSizeLow = cache_data.filesize
		
		FillFindData(byref(fileinfo), DokanFileInfo)
	
	
	return STATUS_SUCCESS

if args.logfile is not None:
	logfile = open(args.logfile, "wt+")
	
def debuglog(*funcargs):
	logline = ""
	for funcarg in funcargs:
		if logline != "":
			logline += " "
		logline += str(funcarg)
	
	time_ms = int(time.time() * 1000)
	print(logline)
	
	if args.logfile is not None:
		logfile.write(str(time_ms) + ": " + logline + "\n")
		logfile.flush()

def dokan_thread_func():
	dokan_options = DOKAN_OPTIONS()
	ctypes.memset(ctypes.byref(dokan_options), 0, sizeof(dokan_options))
	dokan_options.Version = DOKAN_VERSION
	dokan_options.MountPoint = MOUNT_POINT
	dokan_options.Timeout = DOKAN_TIMEOUE_SEC * 1000
	
	dokan_operations = DOKAN_OPERATIONS()
	ctypes.memset(ctypes.byref(dokan_operations), 0, sizeof(dokan_operations))
	dokan_operations.ZwCreateFile = create_file
	dokan_operations.CloseFile = close_file
	dokan_operations.ReadFile = read_file
	dokan_operations.WriteFile = write_file
	dokan_operations.GetFileInformation = get_file_info
	dokan_operations.FindFiles = find_files
	
	dokan2.DokanInit()
	ret = dokan2.DokanMain(ctypes.byref(dokan_options), ctypes.byref(dokan_operations))
	dokan2.DokanShutdown()
	debuglog("dokan result:", ret)

def copyfile(src, dst, exclusive=False):
	f_src = open(src, "rb")
	
	if exclusive:
		f_dst = open(dst, "xb")
	else:
		f_dst = open(dst, "wb")
	
	while True:
		buf = f_src.read(COPY_CHUNK_SIZE)
		if len(buf) == 0:
			break
		f_dst.write(buf)
	
	f_src.close()
	f_dst.close()

raw_file_list = {}
framelist = []
framelist_inv = {}

all_frames = 0
for raw_fname in sorted(os.listdir(args.rawdir)):
	raw_name, ext = os.path.splitext(raw_fname)
	raw_name_l = raw_name.lower()
	if ext.lower() == RAW_EXT.lower():
		raw_file_list[raw_name_l] = raw_name
		framelist.append(raw_name_l)
		framelist_inv[raw_name_l] = all_frames
		all_frames += 1

def job_prepare_thread_func():
	while not exitflag:
		try:
			if job_queue.qsize() == 0 and prefetch_queue.qsize() > 0:
				frame = prefetch_queue.get_nowait()
			else:
				frame = job_queue.get(timeout=0.5)
			
			#if frame is None:
			#	break
			
			debuglog("Thread func(prepare): frame=", frame)
			
			basename_l = framelist[frame]
			rawfile = os.path.join(args.rawdir, basename_l + RAW_EXT.lower())
			
			if tempfile_on_memory:
				cache_data = PyFileCacheData()
				cache_data.from_file(rawfile)
				cache_data.opencount = 0
				raw_cache_data_table[basename_l] = cache_data
			else:
				rawfile_tmp = os.path.join(tempdir, basename_l + RAW_EXT.lower())
				copyfile(rawfile, rawfile_tmp)
			
			job_execute_queue.put(frame)
		except queue.Empty:
			#debuglog("wait(job prepare)")
			pass

def job_execute_thread_func(affinity_mask, affinity_mask_init):
	proc_handle = HANDLE(ctypes.windll.kernel32.GetCurrentProcess())
	
	while not exitflag:
		try:
			frame = job_execute_queue.get(timeout=0.5)
			
			debuglog("Thread func(execute): frame=", frame)
			
			#if frame is None:
			#	break
			
			basename_l = framelist[frame]
			
			if tempfile_on_memory:
				rawfile_tmp = os.path.join(MOUNT_POINT, basename_l + RAW_EXT.lower())
			else:
				rawfile_tmp = os.path.join(tempdir, basename_l + RAW_EXT.lower())
			
			framefile = os.path.join(MOUNT_POINT, basename_l + ".write" + EXT.lower())
			rt_cmd = [RTPATH, "-p", args.pp3file, "-Y"] + RTOPT + ["-o", framefile, "-c", rawfile_tmp]
			
			debuglog(rt_cmd)
			ctypes.windll.kernel32.SetProcessAffinityMask(proc_handle, affinity_mask)
			ret = subprocess.run(rt_cmd)
			ctypes.windll.kernel32.SetProcessAffinityMask(proc_handle, affinity_mask_init)
			
			if ret.returncode == 0:
				debuglog("RT process completed: frame=", frame)
			else:
				debuglog("!!!!!!!!!!!!! RT process exitd with returncode=", ret.returncode, ": frame=", frame)
			
			if tempfile_on_memory:
				#assert not
				if raw_cache_data_table[basename_l].opencount != 0:
					raise
				del raw_cache_data_table[basename_l]
			else:
				os.remove(rawfile_tmp)
			
			result_queue.put(frame)
		except queue.Empty:
			#debuglog("wait(job execute)")
			pass
	
	debuglog("thread exit")

exitflag = False

debuglog(all_frames)

tempdir_inst = tempfile.TemporaryDirectory(prefix="dokan_rt_")
tempdir = tempdir_inst.name
cache_list = []

dokan2 = cdll.LoadLibrary("dokan2.dll")

if not os.path.exists(MOUNT_POINT):
	os.mkdir(MOUNT_POINT)

image_request_queue = queue.Queue()
job_queue = queue.Queue()
job_execute_queue = queue.Queue()
prefetch_queue = queue.Queue()
result_queue = queue.Queue()

dokan_thread = threading.Thread(target=dokan_thread_func, name="dokan")
dokan_thread.start()

proc_handle = HANDLE(ctypes.windll.kernel32.GetCurrentProcess())

DWORD_PTR = ctypes.c_size_t
affinity_mask_init = DWORD_PTR()
_ = DWORD_PTR()
ctypes.windll.kernel32.GetProcessAffinityMask(proc_handle, ctypes.byref(affinity_mask_init), ctypes.byref(_))

job_prepare_thread = threading.Thread(target=job_prepare_thread_func, name="job_prepare")
job_prepare_thread.start()
thread_count = 1

for affinity_info in THREAD_AFFINITIES:
	affinity, threads = affinity_info
	
	for i in range(0, threads):
		thread_count += 1
		job_thread = threading.Thread(target=job_execute_thread_func, name="job" + str(thread_count), args=(affinity, affinity_mask_init))
		job_thread.start()

class ImageCacheEntry:
	def __init__(self, frame, res_queue, cache_data=None):
		self.has_data = False
		
		if cache_data is None:
			cache_data = PyFileCacheData(bufsize=frame_filesize)
		self.cache_data = cache_data
		
		self.wait_list = []
		if res_queue is not None:
			self.wait_list.append(res_queue)
		self.opencount = 0
		self.frame = frame

def find_cache(frame):
	for cache_ent in cache_list:
		if cache_ent.frame == frame:
			return cache_ent
	return None

def find_oldest_cache():
	for cache_ent in cache_list:
		
		#assert not
		if cache_ent.has_data and len(cache_ent.wait_list) > 0:
			raise
		
		#prefetch
		if not cache_ent.has_data and len(cache_ent.wait_list) == 0:
			pass
		
		if cache_ent.has_data and cache_ent.opencount == 0:
			return cache_ent
		
	return None

def prefetch_to_job(cache_ent, res_queue):
	prefetch_frames = []
	
	hit = False
	while True:
		try:
			prefetch_frame = prefetch_queue.get_nowait()
		except queue.Empty:
			break
		
		if prefetch_frame == cache_ent.frame:
			hit = True
			
			#assert not
			if len(cache_ent.wait_list) != 0:
				raise
			if cache_ent.has_data:
				raise
			
			job_queue.put(frame)
			cache_ent.wait_list.append(res_queue)
			#debuglog("prefetch -> job:", frame, id(res_queue))
		else:
			prefetch_frames.append(prefetch_frame)
	
	for prefetch_frame in prefetch_frames:
		prefetch_queue.put(prefetch_frame)
	
	if not hit:
		#assert not
		if len(cache_ent.wait_list) != 0:
			raise
		if cache_ent.has_data:
			raise
		
		cache_ent.wait_list.append(res_queue)
		#debuglog("prefetch already started:", frame, id(res_queue))

def cancel_prefetch_all():
	while True:
		try:
			prefetch_frame = prefetch_queue.get_nowait()
		except queue.Empty:
			break
		
		cache_found = find_cache(prefetch_frame)
		
		#assert not
		if cache_found is None:
			raise
		if len(cache_found.wait_list) != 0:
			raise
		if cache_found.has_data:
			raise
		
		debuglog("remove cache(cancel prefetch all)", cache_found.frame)
		cache_list.remove(cache_found)

#def print_cache_list():
#	print("------------------------------")
#	for cache_ent in cache_list:
#		print(str(cache_ent.frame) + ": name=" + framelist[cache_ent.frame] + " data=" + str(cache_ent.has_data) +
#			" waits=" + str(len(cache_ent.wait_list)) + " open=" + str(cache_ent.opencount))
#	print("------------------------------")

first_frame = False
first_frame_start = False
frame_filesize = 1024 #dummy

while True:
	try:
		if not first_frame_start:
			#1st frame
			#debuglog("add prefetch(1st frame)")
			cache_data_1st = PyFileCacheData()
			new_cache = ImageCacheEntry(0, None, cache_data=cache_data_1st)
			cache_list.append(new_cache)
			prefetch_queue.put(0)
			
			first_frame_start = True
		
		while True:
			try:
				frame = result_queue.get_nowait()
				cache_found = find_cache(frame)
				
				#assert not
				if cache_found is None:
					raise
				if cache_found.has_data:
					raise
				
				#prefetch
				if len(cache_found.wait_list) == 0:
					pass
				
				cache_found.has_data = True
				for res_queue in cache_found.wait_list:
					cache_found.opencount += 1
					#debuglog("Increment opencount", frame, cache_found.opencount-1, "->", cache_found.opencount)
					res_queue.put(cache_found.cache_data)
					#print("put", res_queue)
				cache_found.wait_list = []
				
				if not first_frame:
					if frame != 0:
						#assert not
						raise
					
					frame_filesize = cache_found.cache_data.filesize
					print("1st frame size:", frame_filesize)
					first_frame = True
				
			except queue.Empty:
				break
		
		if not first_frame:
			print("wait 1st frame...")
		else:
			#print_cache_list()
			data_cnt = 0
			open_cnt = 0
			for cache_ent in cache_list:
				if cache_ent.has_data:
					data_cnt += 1
				if cache_ent.opencount > 0:
					open_cnt += 1
			print("Cache/queue:", 
				"req:" + str(image_request_queue.qsize()),
				"res:" + str(result_queue.qsize()),
				"pfc:" + str(prefetch_queue.qsize()),
				"prp:" + str(job_queue.qsize()),
				"exe:" + str(job_execute_queue.qsize()),
				"che:" + str(len(cache_list)),
				"dat:" + str(data_cnt),
				"opn:" + str(open_cnt),
				end="\r")
		
		try:
			timeout = 0.1
			if not first_frame:
				timeout = 0.5
			q = image_request_queue.get(timeout=timeout)
		except queue.Empty:
			continue
		cmd, res_queue, frame = q
		
		if cmd == "close_writer":
			cache_found = find_cache(frame)
			
			#assert not
			if cache_found is None:
				raise
			if cache_found.opencount <= 0:
				raise
			
			cache_found.opencount -= 1
		elif cmd == "close":
			cache_found = find_cache(frame)
			
			#assert not
			if cache_found is None:
				raise
			if cache_found.opencount <= 0:
				raise
			if not cache_found.has_data:
				raise
			
			cache_found.opencount -= 1
			#debuglog("Decrement opencount", frame, cache_found.opencount+1, "->", cache_found.opencount)
		elif cmd == "open_writer":
			cache_found = find_cache(frame)
			if cache_found is None:
				res_queue.put(None)
			elif cache_found.has_data:
				res_queue.put(None)
			else:
				cache_found.opencount += 1
				res_queue.put(cache_found.cache_data)
		elif cmd == "open":
			cache_full = False
			cache_found = find_cache(frame)
			if cache_found is None:
				#まだキャッシュエントリにないフレームということは不連続なアクセス
				cancel_prefetch_all()
				
				if len(cache_list) >= CACHE_SIZE:
					del_cache = find_oldest_cache()
					if del_cache is None:
						cache_full = True
					else:
						basename_l = framelist[del_cache.frame]
						framefile = os.path.join(tempdir, basename_l + EXT.lower())
						#os.remove(framefile)
						cache_list.remove(del_cache)
				
				if not cache_full:
					new_cache = ImageCacheEntry(frame, res_queue)
					cache_list.append(new_cache)
					job_queue.put(frame)
				else:
					debuglog("!!!ERROR!!! cache_full!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!")
					raise
			
			else:
				if cache_found.has_data:
					cache_found.opencount += 1
					#debuglog("Increment opencount(has_data)", frame, cache_found.opencount-1, "->", cache_found.opencount)
					res_queue.put(cache_found.cache_data)
				else:
					if len(cache_found.wait_list) == 0:
						prefetch_to_job(cache_found, res_queue)
					else:
						cache_found.wait_list.append(res_queue)
			
			if not first_frame:
				continue
			
			# prefetch予約
			for step in range(1, PREFETCH_SIZE+1):
				prefetch_frame = frame + step
				if prefetch_frame >= all_frames:
					break
				
				if find_cache(prefetch_frame) is not None:
					#すでにキャッシュに乗っている
					continue
				
				if len(cache_list) >= CACHE_SIZE:
					del_cache = find_oldest_cache()
					if del_cache is None:
						break
					
					basename_l = framelist[del_cache.frame]
					#framefile = os.path.join(tempdir, basename_l + EXT.lower())
					#os.remove(framefile)
					cache_list.remove(del_cache)
				
				#prefetch
				#debuglog("add prefetch", prefetch_frame)
				new_cache = ImageCacheEntry(prefetch_frame, None)
				cache_list.append(new_cache)
				prefetch_queue.put(prefetch_frame)
			
		else:
			#assert not
			raise
	except KeyboardInterrupt:
		exitflag = True
		debuglog("KeyboardInterrupt")
		break
	except:
		exitflag = True
		dokan2.DokanRemoveMountPoint(MOUNT_POINT)
		raise

dokan2.DokanRemoveMountPoint(MOUNT_POINT)

del tempdir_inst
os.remove(MOUNT_POINT)
