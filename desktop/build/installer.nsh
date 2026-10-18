; Close a leftover Easy-Books process tree before overwriting files.
; A crashed Electron (or install-over-running) leaves easybooks-backend.exe
; bound to 127.0.0.1:8000 (WinError 10048 on the next launch).
!macro customInit
  nsExec::ExecToLog '"$SYSDIR\taskkill.exe" /F /IM Easy-Books.exe /T'
  nsExec::ExecToLog '"$SYSDIR\taskkill.exe" /F /IM easybooks-backend.exe /T'
!macroend

; Start Menu entries for the field tools copied next to Easy-Books.exe.
!macro customInstall
  CreateShortCut "$SMPROGRAMS\Easy-Books\Extend Trial (15 days).lnk" "$INSTDIR\Extend_Trial.bat"
  CreateShortCut "$SMPROGRAMS\Easy-Books\Expire Trial.lnk" "$INSTDIR\Expire_Trial.bat"
  CreateShortCut "$SMPROGRAMS\Easy-Books\Activate License.lnk" "$INSTDIR\Activate_License.bat"
  CreateShortCut "$SMPROGRAMS\Easy-Books\Deactivate License.lnk" "$INSTDIR\Deactivate_License.bat"
!macroend

!macro customUnInstall
  Delete "$SMPROGRAMS\Easy-Books\Extend Trial (15 days).lnk"
  Delete "$SMPROGRAMS\Easy-Books\Expire Trial.lnk"
  Delete "$SMPROGRAMS\Easy-Books\Activate License.lnk"
  Delete "$SMPROGRAMS\Easy-Books\Deactivate License.lnk"
!macroend
