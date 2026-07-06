import sys
import os
import traceback
import multiprocessing
import subprocess
import shlex
import fractions
import json
import functools

from PySide6.QtCore import *
from PySide6.QtWidgets import *

default_setting = r'{"ffmpeg_path": "ffmpeg", "ffmpeg_filter_pre": "scale=out_color_matrix=bt709:out_range=tv,format=yuv444p16le", "ffmpeg_filter": "", "ffmpeg_filter_post": "format=yuv444p12le,setpts=PTS-STARTPTS", "video_opts": [["-cpu-used", "6"], ["-crf", "15"], ["-vcodec", "libaom-av1"], ["-bsf:v", "av1_metadata=color_primaries=1:transfer_characteristics=1:matrix_coefficients=1:color_range=tv"]], "use_audio": true, "audio_path": "", "audio_delay": 0.0, "audio_opts": [["-acodec", "pcm_f32le"]]}'

def errorstring():
	info = sys.exc_info()
	tb = traceback.format_tb(info[2])
	
	err_str = ""
	for tbi in tb:
		err_str += tbi
	err_str += str( info[0] ) + "\n" + str( info[1] )
	
	return err_str

def megbox_error_worker(title, msg):
	app = QApplication()
	QMessageBox.critical(None, title, msg)

def megbox_error(title, msg):
	p = multiprocessing.Process(target=megbox_error_worker, args=(title, msg))
	p.start()
	p.join()

class CmdOptTableWidget():
	def __init__(self):
		super().__init__()
		self.ready = False
		self.widget = QTableWidget()
		self.widget.setColumnCount(3)
		self.widget.setHorizontalHeaderLabels(["", "opt", "value"])
		self.widget.setColumnWidth(0, 30)
		self.widget.setColumnWidth(1, 100)
		self.widget.setColumnWidth(2, 300)
		self.widget.verticalHeader().hide()
		self.widget.cellChanged.connect(self.cell_changed)
		
		self.change_callback = None
		
		self.set_opts([])
		self.ready = True
	
	def del_button_pushed(self, row):
		self.widget.removeRow(row)
		self.update_del_buttons()
		if self.change_callback is not None:
			self.change_callback()
	
	def set_opts(self, opt_list):
		opts_count = len(opt_list)
		self.widget.setRowCount(opts_count + 1)
		
		for row in range(0, opts_count):
			self.widget.setItem(row, 1, QTableWidgetItem(opt_list[row][0]))
			self.widget.setItem(row, 2, QTableWidgetItem(opt_list[row][1]))
		
		self.widget.setItem(opts_count, 1, QTableWidgetItem(""))
		self.widget.setItem(opts_count, 2, QTableWidgetItem(""))
		
		self.update_del_buttons()
	
	def get_opts(self):
		opt_list = []
		for row in range(0, self.widget.rowCount()-1):
			opt_name = self.widget.item(row, 1).text()
			opt_value = self.widget.item(row, 2).text()
			opt_list.append((opt_name, opt_value))
		
		return opt_list
	
	def update_del_buttons(self):
		rowcount = self.widget.rowCount()
		for row in range(0, rowcount - 1):
			del_button = QPushButton("X")
			del_button.clicked.connect(functools.partial(self.del_button_pushed, row))
			self.widget.setCellWidget(row, 0, del_button)
		
		self.widget.setCellWidget(rowcount, 0, None)
	
	def cell_changed(self, row, col):
		if not self.ready:
			return
		
		opt_name = self.widget.item(row, 1).text()
		rowcount = self.widget.rowCount()
		
		if row == rowcount - 1:
			if opt_name != "":
				self.widget.setRowCount(rowcount+1)
				self.widget.setItem(rowcount, 1, QTableWidgetItem(""))
				self.widget.setItem(rowcount, 2, QTableWidgetItem(""))
		else:
			if opt_name == "":
				self.widget.removeRow(row)
		
		self.update_del_buttons()
		
		if self.change_callback is not None:
			self.change_callback()

class SettingDialog(QDialog):
	def __init__(self, ret_queue, parent=None):
		super().__init__(parent)
		self.setWindowTitle("Encoder Settings")
		self.ready = False
		
		self.cmd = None
		self.ret_queue = ret_queue
		
		self.width = int(sys.argv[1])
		self.height = int(sys.argv[2])
		self.fps_num = int(sys.argv[3])
		self.fps_den = int(sys.argv[4])
		self.pix_fmt = sys.argv[5]
		self.start_f = int(sys.argv[6])
		self.end_f = int(sys.argv[7])
		self.output_file = sys.argv[8]
		
		if self.end_f >= 18446744073709551615:
			self.end_f = None
		
		self.fps = fractions.Fraction(self.fps_num, self.fps_den)
		
		layout_top = QVBoxLayout()
		layout_grid = QGridLayout()
		
		row = 0
		width_label = QLabel("Width:")
		width_val = QLabel(str(self.width))
		layout_grid.addWidget(width_label, row, 0)
		layout_grid.addWidget(width_val, row, 1)
		
		row += 1
		height_label = QLabel("Height:")
		height_val = QLabel(str(self.height))
		layout_grid.addWidget(height_label, row, 0)
		layout_grid.addWidget(height_val, row, 1)
		
		row += 1
		frame_rate_label = QLabel("Frame Rate:")
		frame_rate_val = QLabel(str(self.fps))
		layout_grid.addWidget(frame_rate_label, row, 0)
		layout_grid.addWidget(frame_rate_val, row, 1)
		
		row += 1
		pixfmt_label = QLabel("Pixel Format:")
		pixfmt_val = QLabel(self.pix_fmt)
		layout_grid.addWidget(pixfmt_label, row, 0)
		layout_grid.addWidget(pixfmt_val, row, 1)
		
		row += 1
		start_frame_label = QLabel("Start Frame:")
		start_frame_val = QLabel(str(self.start_f))
		layout_grid.addWidget(start_frame_label, row, 0)
		layout_grid.addWidget(start_frame_val, row, 1)
		
		row += 1
		end_frame_label = QLabel("End Frame:")
		if self.end_f is None:
			end_frame_val = QLabel("(Inf)")
		else:
			end_frame_val = QLabel(str(self.end_f))
		layout_grid.addWidget(end_frame_label, row, 0)
		layout_grid.addWidget(end_frame_val, row, 1)
		
		row += 1
		output_label = QLabel("Output:")
		output_val = QLabel(self.output_file)
		layout_grid.addWidget(output_label, row, 0)
		layout_grid.addWidget(output_val, row, 1)
		
		###
		
		row += 1
		line1 = QFrame()
		line2 = QFrame()
		line1.setFrameShape(QFrame.HLine)
		line1.setFrameShadow(QFrame.Sunken)
		line2.setFrameShape(QFrame.HLine)
		line2.setFrameShadow(QFrame.Sunken)
		layout_grid.addWidget(line1, row, 0)
		layout_grid.addWidget(line2, row, 1)
		
		row += 1
		ffmpeg_path_label = QLabel("FFmpeg path:")
		self.ffmpeg_path_edit = QLineEdit()
		layout_grid.addWidget(ffmpeg_path_label, row, 0)
		layout_grid.addWidget(self.ffmpeg_path_edit, row, 1)
		self.ffmpeg_path_edit.textChanged.connect(self.update_command_line)
		
		row += 1
		ffmpeg_filter_pre_label = QLabel("Video Filter(Pre):")
		self.ffmpeg_filter_pre_edit = QLineEdit()
		layout_grid.addWidget(ffmpeg_filter_pre_label, row, 0)
		layout_grid.addWidget(self.ffmpeg_filter_pre_edit, row, 1)
		self.ffmpeg_filter_pre_edit.textChanged.connect(self.update_command_line)
		
		row += 1
		ffmpeg_filter_label = QLabel("Video Filter:")
		self.ffmpeg_filter_edit = QLineEdit()
		layout_grid.addWidget(ffmpeg_filter_label, row, 0)
		layout_grid.addWidget(self.ffmpeg_filter_edit, row, 1)
		self.ffmpeg_filter_edit.textChanged.connect(self.update_command_line)
		
		row += 1
		ffmpeg_filter_post_label = QLabel("Video Filter(Post):")
		self.ffmpeg_filter_post_edit = QLineEdit()
		layout_grid.addWidget(ffmpeg_filter_post_label, row, 0)
		layout_grid.addWidget(self.ffmpeg_filter_post_edit, row, 1)
		self.ffmpeg_filter_post_edit.textChanged.connect(self.update_command_line)
		
		row += 1
		video_opts_label = QLabel("Video Opts:")
		self.video_opts_edit = CmdOptTableWidget()
		layout_grid.addWidget(video_opts_label, row, 0)
		layout_grid.addWidget(self.video_opts_edit.widget, row, 1)
		self.video_opts_edit.change_callback = self.update_command_line
		
		row += 1
		use_audio_label = QLabel("Use audio:")
		self.use_audio = QCheckBox()
		self.use_audio.setChecked(True)
		layout_grid.addWidget(use_audio_label, row, 0)
		layout_grid.addWidget(self.use_audio, row, 1)
		self.use_audio.stateChanged.connect(self.audio_checkbox_changed)
		
		row += 1
		audio_path_label = QLabel("Audio path:")
		self.audio_path_edit = QLineEdit()
		layout_grid.addWidget(audio_path_label, row, 0)
		layout_grid.addWidget(self.audio_path_edit, row, 1)
		self.audio_path_edit.textChanged.connect(self.update_command_line)
		
		row += 1
		audio_delay_label = QLabel("Audio delay:")
		self.audio_delay_edit = QDoubleSpinBox()
		self.audio_delay_edit.setRange(-10000000.0, 10000000.0)
		self.audio_delay_edit.setSuffix(" ms")
		layout_grid.addWidget(audio_delay_label, row, 0)
		layout_grid.addWidget(self.audio_delay_edit, row, 1)
		self.audio_delay_edit.valueChanged.connect(self.update_command_line)
		
		row += 1
		audio_opts_label = QLabel("Audio Opts:")
		self.audio_opts_edit = CmdOptTableWidget()
		layout_grid.addWidget(audio_opts_label, row, 0)
		layout_grid.addWidget(self.audio_opts_edit.widget, row, 1)
		self.audio_opts_edit.change_callback = self.update_command_line
		
		row += 1
		cmdline_label = QLabel("FFmpeg command line:")
		self.cmdline_edit = QTextEdit()
		self.cmdline_edit.setReadOnly(True)
		layout_grid.addWidget(cmdline_label, row, 0)
		layout_grid.addWidget(self.cmdline_edit, row, 1)
		
		### 
		setting_save_load_layout = QHBoxLayout()
		setting_save_load_label = QLabel("Load/Save setting:")
		load_button = QPushButton("Load")
		load_button.clicked.connect(self.load_clicked)
		save_button = QPushButton("Save")
		save_button.clicked.connect(self.save_clicked)
		setting_save_load_layout.addWidget(setting_save_load_label)
		setting_save_load_layout.addWidget(load_button)
		setting_save_load_layout.addWidget(save_button)
		
		
		ok_button = QPushButton("OK")
		ok_button.clicked.connect(self.ok_clicked)
		
		layout_top.addLayout(layout_grid)
		layout_top.addLayout(setting_save_load_layout)
		layout_top.addWidget(ok_button)
		
		self.setLayout(layout_top)
		
		
		####
		try:
			script_dir = os.path.dirname(__file__)
			setting_file = os.path.join(script_dir, "setting.json")
			if not os.path.isfile(setting_file):
				raise
			self.load_setting_from_file(setting_file)
		except:
			print("Load default setting", flush=True)
			
			setting_dict = json.loads(default_setting)
			self.load_setting(setting_dict)
		
		self.make_command_line()
		self.ready = True
	
	def make_command_line(self):
		cmd = []
		
		cmd += [self.ffmpeg_path_edit.text()]
		cmd += ["-y", "-f", "rawvideo"]
		cmd += ["-r", str(self.fps)]
		cmd += ["-pix_fmt", self.pix_fmt]
		cmd += ["-video_size", str(self.width) + "x" + str(self.height)]
		cmd += ["-i", "-"]
		
		if self.use_audio.isChecked():
			cmd += ["-i", self.audio_path_edit.text()]
		
		if self.end_f is not None:
			vframes = self.end_f - self.start_f
			cmd += ["-vframes", str( vframes)]
		else:
			vframes = None
		
		filter_str = ""
		filter_pre = self.ffmpeg_filter_pre_edit.text()
		if filter_pre != "":
			filter_str += "," + filter_pre
		
		filter = self.ffmpeg_filter_edit.text()
		if filter != "":
			filter_str += "," + filter
		
		filter_post = self.ffmpeg_filter_post_edit.text()
		if filter_post != "":
			filter_str += "," + filter_post
		
		if self.use_audio.isChecked():
			fps_float = float(self.fps)
			audio_delay = self.audio_delay_edit.value() / 1000
			audio_offset = float(self.start_f) / fps_float - audio_delay
			audio_filter = "atrim=" + str(audio_offset)
			if vframes is not None:
				audio_end = vframes / fps_float + audio_offset
				audio_filter += ":end=" + str(audio_end)
			else:
				cmd += ["-shortest"]
			
			audio_filter += ",asetpts=PTS-STARTPTS"
			filter_str += ";" + audio_filter
		else:
			cmd += ["-an"]
		
		if filter_str != "":
			filter_str = filter_str[1:]
			cmd += ["-filter_complex", filter_str]
		
		for opt_name, opt_value in self.video_opts_edit.get_opts():
			if opt_value == "":
				cmd += [opt_name]
			elif opt_value == r'""':
				cmd += [opt_name, ""]
			else:
				cmd += [opt_name, opt_value]
		
		if self.use_audio.isChecked():
			for opt_name, opt_value in self.audio_opts_edit.get_opts():
				if opt_value == "":
					cmd += [opt_name]
				elif opt_value == r'""':
					cmd += [opt_name, ""]
				else:
					cmd += [opt_name, opt_value]
		
		cmd += [self.output_file]
		
		cmdline = shlex.join(cmd)
		self.cmdline_edit.setText(cmdline)
		self.cmd = cmd
	
	def update_command_line(self):
		if self.ready:
			self.make_command_line()
	
	def audio_checkbox_changed(self):
		use_audio = self.use_audio.isChecked()
		self.audio_path_edit.setEnabled(use_audio)
		self.audio_delay_edit.setEnabled(use_audio)
		self.audio_opts_edit.widget.setEnabled(use_audio)
		
		self.make_command_line()
	
	def ok_clicked(self):
		self.ret_queue.put(self.cmd)
		self.close()
		
		script_dir = os.path.dirname(__file__)
		setting_file = os.path.join(script_dir, "setting.json")
		self.save_setting_to_file(setting_file)
	
	def load_setting_from_file(self, loadpath):
		f = open(loadpath, "rt", encoding="utf-8")
		setting_json = f.read()
		f.close()
		
		setting_dict = json.loads(setting_json)
		self.load_setting(setting_dict)
	
	def load_clicked(self):
		script_dir = os.path.dirname(__file__)
		loadpath, ext = QFileDialog.getOpenFileName(dir=script_dir, filter="*.vdffs")
		if loadpath == "":
			return
		
		if os.path.splitext(loadpath)[1] == "":
			loadpath += ext
		self.load_setting_from_file(loadpath)
	
	def save_setting_to_file(self, savepath):
		setting_json = json.dumps(self.dump_setting())
		f = open(savepath, "wt", encoding="utf-8")
		f.write(setting_json)
		f.close()
	
	def save_clicked(self):
		script_dir = os.path.dirname(__file__)
		savepath, ext = QFileDialog.getSaveFileName(dir=script_dir, filter="*.vdffs")
		if savepath == "":
			return
		
		if os.path.splitext(savepath)[1] == "":
			savepath += ext
		self.save_setting_to_file(savepath)
	
	def dump_setting(self):
		setting_dict = {}
		
		setting_dict["ffmpeg_path"] = self.ffmpeg_path_edit.text()
		setting_dict["ffmpeg_filter_pre"] = self.ffmpeg_filter_pre_edit.text()
		setting_dict["ffmpeg_filter"] = self.ffmpeg_filter_edit.text()
		setting_dict["ffmpeg_filter_post"] = self.ffmpeg_filter_post_edit.text()
		setting_dict["video_opts"] = self.video_opts_edit.get_opts()
		
		setting_dict["use_audio"] = self.use_audio.isChecked()
		setting_dict["audio_path"] = self.audio_path_edit.text()
		setting_dict["audio_delay"] = self.audio_delay_edit.value()
		setting_dict["audio_opts"] = self.audio_opts_edit.get_opts()
		
		return setting_dict

	def load_setting(self, setting_dict):
		self.ffmpeg_path_edit.setText(setting_dict["ffmpeg_path"])
		self.ffmpeg_filter_pre_edit.setText(setting_dict["ffmpeg_filter_pre"])
		self.ffmpeg_filter_edit.setText(setting_dict["ffmpeg_filter"])
		self.ffmpeg_filter_post_edit.setText(setting_dict["ffmpeg_filter_post"])
		self.video_opts_edit.set_opts(setting_dict["video_opts"])
		
		self.use_audio.setChecked(setting_dict["use_audio"])
		self.audio_path_edit.setText(setting_dict["audio_path"])
		self.audio_delay_edit.setValue(setting_dict["audio_delay"])
		self.audio_opts_edit.set_opts(setting_dict["audio_opts"])

def setting_dialog_worker(ret_queue):
	app = QApplication()
	
	try:
		dlg = SettingDialog(ret_queue)
		dlg.exec()
		ret_queue.put(None)
	except:
		QMessageBox.critical(None, "Error", errorstring())
		print(errorstring(), flush=True)
		ret_queue.put(None)

def setting_dialog():
	ret_queue = multiprocessing.Queue()
	p = multiprocessing.Process(target=setting_dialog_worker, args=(ret_queue,))
	p.start()
	p.join()
	cmd = ret_queue.get()
	return cmd

if __name__ == '__main__':
	exit_code = 0
	try:
		cmd = setting_dialog()
		if cmd is None:
			exit_code = 99
		else:
			process = subprocess.Popen(cmd, stdin=subprocess.PIPE)

			while True:
				readbuf = sys.stdin.buffer.read(1024*1024)
				readlen = len(readbuf)
				#print("readlen", readlen)
				process.stdin.write(readbuf)
				if readlen < 1024*1024:
					break
			
			process.stdin.close()
			process.wait()
			if process.returncode != 0:
				raise
	except:
		megbox_error("Error", errorstring())
		print(errorstring(), flush=True)
		sys.exit(1)
	
	sys.exit(exit_code)
