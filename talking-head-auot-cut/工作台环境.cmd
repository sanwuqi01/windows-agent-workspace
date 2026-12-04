@echo off
rem Guangji doctor-IP workbench environment
call "C:\Users\Administrator\.office-agent\tools\env.cmd"
set "PATH=C:\Users\Administrator\ffmpeg-dl\bin;C:\Users\Administrator\.workbuddy\binaries\python\envs\asr-win\Lib\site-packages\torch\lib;%PATH%"
set "JIANYING_DRAFT_ROOT=D:\JY\JianyingPro Drafts"
rem GPU switch per stage (KBCG-FIX-02). Transcription (faster-whisper / CTranslate2 4.8.2) runs on CUDA;
rem alignment is pinned to CPU because torch 2.14.0+cu126 has no sm_120 kernels (CPU ~12s per 88s clip).
rem Do NOT set CUDA_VISIBLE_DEVICES=-1: it hides the GPU from every child process, so transcription loses CUDA too.
rem Why: skill deploy notes (bootstrap doc) appendix A-2 "GPU policy" in kbcg-xgz-win-workbuddy.
set "KBCG_ALIGNER_DEVICE=cpu"
set "PYTHONUTF8=1"
