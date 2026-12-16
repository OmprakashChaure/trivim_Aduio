; Trivim's local service saves a running recording before it exits. Give it time to finish before its files are
; replaced or removed, and end it only if it does not.
!macro TrivimStopService
  !insertmacro CheckIfAppIsRunning "$INSTDIR\${MAINBINARYNAME}.exe" "${PRODUCTNAME}"
  StrCpy $R8 0
  ${Do}
    nsis_tauri_utils::FindProcessCurrentUser "trivim-backend.exe"
    Pop $R9
    ${If} $R9 <> 0
      ${ExitDo}
    ${EndIf}
    IntOp $R8 $R8 + 1
    ${If} $R8 > 50
      nsis_tauri_utils::KillProcessCurrentUser "trivim-backend.exe"
      Pop $R9
      Sleep 1000
      ${ExitDo}
    ${EndIf}
    Sleep 500
  ${Loop}
!macroend

!macro NSIS_HOOK_PREINSTALL
  !insertmacro TrivimStopService
!macroend

!macro NSIS_HOOK_PREUNINSTALL
  !insertmacro TrivimStopService
!macroend
