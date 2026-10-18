; Close a leftover Easy-Books process tree before overwriting files.
; A crashed Electron (or install-over-running) leaves easybooks-backend.exe
; bound to 127.0.0.1:8000 (WinError 10048 on the next launch).
!macro customInit
  nsExec::ExecToLog '"$SYSDIR\taskkill.exe" /F /IM Easy-Books.exe /T'
  nsExec::ExecToLog '"$SYSDIR\taskkill.exe" /F /IM easybooks-backend.exe /T'
!macroend
