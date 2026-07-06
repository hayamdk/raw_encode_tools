cd /D %~dp0

set BASEPATH=X:\DSC_0000
set VFS=C:\vfs

python pyvfs.py ^
	--rawdir  %BASEPATH%_lossless ^
	--pp3file %BASEPATH%.pp3 ^
	--mountpoint %VFS% ^
	--use_16bit ^
	--thread_mode rpl_8p16e ^
	--n_cache_frames 32

pause
