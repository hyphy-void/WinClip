Unicode true
RequestExecutionLevel user
!include "MUI2.nsh"
!include "LogicLib.nsh"
!include "x64.nsh"
!include "nsDialogs.nsh"
!include "WordFunc.nsh"
!include "FileFunc.nsh"
Var Portable
Var Target
Var Picker
Var PurgeFlag
Name "WinClip"
VIProductVersion "${VERSION}.0"
VIAddVersionKey /LANG=2052 "ProductVersion" "${VERSION}"
VIAddVersionKey /LANG=2052 "ProductName" "WinClip"
VIAddVersionKey /LANG=2052 "FileDescription" "WinClip 安装程序"
VIAddVersionKey /LANG=2052 "FileVersion" "${VERSION}"
VIAddVersionKey /LANG=2052 "LegalCopyright" "Copyright (c) 2026 darakcheeff"
OutFile "${OUTFILE}"
InstallDir "$LOCALAPPDATA\Programs\L2HC"
!define MUI_ICON "winclip.ico"
!define MUI_UNICON "winclip.ico"
!define MUI_WELCOMEPAGE_TITLE "安装 WinClip"
!ifdef RUST_TRAY
!define MUI_WELCOMEPAGE_TEXT "用于 Windows 的 L2HC 协议补丁，由第三方独立开发。$\r$\n$\r$\n请先在 Windows 中配对 FreeClip 2。安装时，Windows 会请求管理员授权，用于安装驱动和配置按需运行的音频连接任务。WinClip 运行期间，耳机连接后自动启用 L2HC。退出服务后恢复 Windows 原厂驱动。$\r$\n$\r$\n当前是开发版，包含未签名驱动。首次安装驱动前请先通过 Windows 高级启动进入「启动设置」，选择 7「禁用驱动程序强制签名」。该选项仅本次启动有效。"
!else
!define MUI_WELCOMEPAGE_TEXT "用于 Windows 的 L2HC 协议补丁，由第三方独立开发。$\r$\n$\r$\n请先配对 FreeClip 2。本地开发版包含未签名的蓝牙驱动和 L2HC Audio 虚拟扬声器。$\r$\n$\r$\n请通过高级启动进入「启动设置」，选择 7「禁用驱动程序强制签名」。该选项仅本次启动有效。安装时需要管理员授权。"
!endif
!insertmacro MUI_PAGE_WELCOME
Page custom PickDevice ConfirmDevice
!insertmacro MUI_PAGE_INSTFILES
!define MUI_FINISHPAGE_TITLE "WinClip 已配置"
!define MUI_FINISHPAGE_TEXT "耳机连接后自动启用 L2HC。关闭主窗口会保留托盘服务。在托盘选择「退出服务」即可恢复 Windows 原厂驱动。$\r$\n$\r$\n默认使用 96 kHz、24 bit 和 960 kbps 优先的自适应播放。"
!insertmacro MUI_PAGE_FINISH
!ifdef RUST_TRAY
Var PurgeBox
UninstPage custom un.ConfirmRemoval un.ReadRemoval
!else
!insertmacro MUI_UNPAGE_CONFIRM
!endif
!insertmacro MUI_UNPAGE_INSTFILES
!insertmacro MUI_LANGUAGE "SimpChinese"
!ifdef RUST_TRAY
Function un.ConfirmRemoval
  !insertmacro MUI_HEADER_TEXT "卸载 WinClip" "请选择要移除的内容。"
  nsDialogs::Create 1018
  Pop $0
  ${If} $0 == error
    SetErrorLevel 1
    Quit
  ${EndIf}
  ${NSD_CreateLabel} 0 0 100% 32u "卸载将停止 WinClip，恢复 Windows 原厂蓝牙驱动，移除虚拟耳机、配套任务、程序文件和开始菜单快捷方式。"
  Pop $0
  ${NSD_CreateLabel} 0 34u 100% 20u "安装位置  $INSTDIR"
  Pop $0
  ${NSD_CreateCheckbox} 0 60u 100% 14u "彻底卸载"
  Pop $PurgeBox
  ${NSD_CreateLabel} 12u 77u 94% 34u "额外删除当前用户的 WinClip 设置、日志和未使用的配套驱动包。设置删除后无法恢复。不勾选则保留这些内容。"
  Pop $0
  ${NSD_CreateLabel} 0 118u 100% 20u "两种方式均保留蓝牙配对和开发备份。"
  Pop $0
  nsDialogs::Show
FunctionEnd
Function un.ReadRemoval
  ${NSD_GetState} $PurgeBox $0
  ${If} $0 == ${BST_CHECKED}
    StrCpy $PurgeFlag " --purge"
  ${EndIf}
FunctionEnd
!endif
Function PickDevice
  !insertmacro MUI_HEADER_TEXT "选择耳机" "仅更改所选 FreeClip 2 的立体声驱动"
  InitPluginsDir
  SetOutPath "$PLUGINSDIR"
  File /oname=picker.exe "${HELPER}"
  nsDialogs::Create 1018
  Pop $0
  ${If} $0 == error
    Abort
  ${EndIf}
  ${NSD_CreateLabel} 0 4u 100% 20u "将耳机取出并连接电脑。多副同名耳机可按蓝牙地址区分。"
  Pop $0
  ${NSD_CreateDropList} 0 28u 100% 90u ""
  Pop $Picker
  ${NSD_CreateButton} 0 56u 72u 17u "蓝牙设置"
  Pop $0
  ${NSD_OnClick} $0 OpenSettings
  ${NSD_CreateButton} 80u 56u 70u 17u "刷新列表"
  Pop $0
  ${NSD_OnClick} $0 RefreshClick
  ${NSD_CreateLabel} 0 90u 100% 38u "若已启用 L2HC，只列出当前使用的耳机。要更换耳机，请先从托盘退出服务。"
  Pop $0
  Call RefreshTargets
  nsDialogs::Show
FunctionEnd
Function OpenSettings
  Pop $0
  ExecShell "open" "ms-settings:bluetooth"
FunctionEnd
Function RefreshClick
  Pop $0
  Call RefreshTargets
FunctionEnd
Function RefreshTargets
  SendMessage $Picker ${CB_RESETCONTENT} 0 0
  nsExec::ExecToStack '"$PLUGINSDIR\picker.exe" targets'
  Pop $0
  Pop $1
  ${If} $0 != 0
    Return
  ${EndIf}
  StrCpy $2 1
  ${Do}
    ClearErrors
    ${WordFind} "$1" "|" "E+$2" $3
    IfErrors done
    StrLen $4 $3
    ${If} $4 != 12
      Goto done
    ${EndIf}
    ${NSD_CB_AddString} $Picker "HUAWEI FreeClip 2   ·   $3"
    IntOp $2 $2 + 1
  ${Loop}
done:
  ${If} $2 == 2
    SendMessage $Picker ${CB_SETCURSEL} 0 0
  ${EndIf}
FunctionEnd
Function ConfirmDevice
  ${NSD_GetText} $Picker $0
  ${If} $0 == ""
    MessageBox MB_ICONINFORMATION "请先连接耳机，刷新列表并选择一副 FreeClip 2。"
    Abort
  ${EndIf}
  StrCpy $Target $0 12 -12
FunctionEnd
!define KEY "Software\Microsoft\Windows\CurrentVersion\Uninstall\L2HCNative"
!macro CloseTray
  FindWindow $0 "L2HC.Native.Tray"
  ${If} $0 != 0
    SendMessage $0 ${WM_CLOSE} 0 0 /TIMEOUT=3000
    StrCpy $1 0
    ${Do}
      Sleep 250
      FindWindow $0 "L2HC.Native.Tray"
      ${If} $0 == 0
        Sleep 1200
        ${ExitDo}
      ${EndIf}
      IntOp $1 $1 + 1
      ${If} $1 > 300
        SetErrorLevel 1460
        Abort "等待播放停止超时，请退出托盘后重试。"
      ${EndIf}
    ${Loop}
  ${EndIf}
!macroend
!macro DriverFiles Base
  SetOutPath "${Base}\build\native\install"
  File "${HELPER}"
  SetOutPath "${Base}\build\native\bth\package"
  File "${ROOT}\build\native\bth\package\L2hcBth.inf"
  File "${ROOT}\build\native\bth\package\L2hcBth.sys"
  File "${ROOT}\build\native\bth\package\L2hcBth.cat"
  SetOutPath "${Base}\build\audio\package"
  File "${ROOT}\build\audio\package\L2hcAudio.inf"
  File "${ROOT}\build\audio\package\L2hcAudio.sys"
  File "${ROOT}\build\audio\package\L2hcAudio.cat"
!macroend
Section
!ifdef EXPORT_UNINSTALLER
  WriteUninstaller "$EXEDIR\Uninstall.exe"
!else
  ${IfNot} ${RunningX64}
    Abort "需要 64 位 Windows。"
  ${EndIf}
!ifdef RUST_TRAY
  ; Portable extraction never touches an installed tray, registry, tasks or PnP.
  ${GetParameters} $0
  ClearErrors
  ${GetOptions} $0 "/PORTABLE" $1
  ${IfNot} ${Errors}
    IfSilent +2
    Abort
    StrCpy $Portable 1
    StrCmp "$INSTDIR" "$LOCALAPPDATA\Programs\L2HC" reject
    IfFileExists "$INSTDIR\Uninstall.exe" reject
    IfFileExists "$INSTDIR\WinClip.portable" upgrade
    IfFileExists "$INSTDIR\*.*" reject extract
reject:
    SetErrorLevel 2
    Abort "请使用空的便携版目录。"
upgrade:
    ; Allow the old updater to release its executable and Qt DLLs.
    Sleep 1500
    Goto extract
  ${EndIf}
!endif
  InitPluginsDir
  DetailPrint "正在检查耳机、原厂驱动和安装包…"
  !insertmacro DriverFiles "$PLUGINSDIR"
check:
  nsExec::ExecToLog '"$PLUGINSDIR\build\native\install\l2hc-install.exe" preflight $Target'
  Pop $0
  ${If} $0 == 1168
    MessageBox MB_YESNO|MB_ICONQUESTION "未找到可用的 FreeClip 2。是否打开蓝牙设置进行配对？" /SD IDNO IDNO failed
    ExecShell "open" "ms-settings:bluetooth"
    MessageBox MB_RETRYCANCEL "完成配对并连接耳机后，单击“重试”。" /SD IDCANCEL IDRETRY check
    Goto failed
  ${ElseIf} $0 == 52
    MessageBox MB_OK|MB_ICONEXCLAMATION "有多个匹配的耳机或虚拟端点。请只保留一个目标再试。" /SD IDOK
    Goto failed
  ${ElseIf} $0 == 577
    MessageBox MB_OK|MB_ICONSTOP "驱动文件缺失或与安装助手不匹配，请重新构建安装包。" /SD IDOK
    Goto failed
  ${ElseIf} $0 != 0
    MessageBox MB_OK|MB_ICONSTOP "无法确认原厂驱动可恢复（$0）。请检查设备管理器。" /SD IDOK
    Goto failed
  ${EndIf}
  Goto ready
failed:
  SetErrorLevel 1
  Abort "预检未通过。尚未修改现有安装。"
ready:
  !insertmacro CloseTray
  DetailPrint "检查通过，正在安装托盘管理程序…"
extract:
  SetOutPath "$INSTDIR"
!ifdef RUST_TRAY
  File /oname=WinClip.exe "${RUST_TRAY}"
  File "${ROOT}\build\rust\Rust-LICENSES.txt"
  File "${ROOT}\build\rust\Qt6Core.dll"
  File "${ROOT}\build\rust\Qt6Gui.dll"
  File "${ROOT}\build\rust\Qt6Widgets.dll"
  File "winclip.ico"
  SetOutPath "$INSTDIR\platforms"
  File "${ROOT}\build\rust\platforms\qwindows.dll"
  SetOutPath "$INSTDIR\styles"
  File "${ROOT}\build\rust\styles\qmodernwindowsstyle.dll"
  SetOutPath "$INSTDIR\imageformats"
  File "${ROOT}\build\rust\imageformats\qico.dll"
  SetOutPath "$INSTDIR\qt-notices"
  File "${ROOT}\build\rust\qt-notices\*.txt"
  File "${ROOT}\build\rust\qt-notices\qtbase-6.10.2.cdx.json"
  SetOutPath "$INSTDIR"
!else
  File "${ROOT}\build\desktop\dist\WinClip.exe"
!endif
  File "${ROOT}\build\audio\SysVAD-LICENSE.txt"
  File "${ROOT}\LICENSE"
  File "${ROOT}\SECURITY.md"
  File "${ROOT}\THIRD_PARTY_NOTICES.md"
  File "${ROOT}\player\LICENSE-BlueCaster.txt"
  !insertmacro DriverFiles "$INSTDIR"
  SetOutPath "$INSTDIR"
  ${If} $Portable == 1
    FileOpen $0 "$INSTDIR\WinClip.portable" w
    FileWrite $0 "${VERSION}"
    FileClose $0
    SetErrorLevel 0
    Return
  ${EndIf}
  WriteUninstaller "$INSTDIR\Uninstall.exe"
  WriteRegStr HKCU "${KEY}" "DisplayName" "WinClip"
  WriteRegStr HKCU "${KEY}" "DisplayVersion" "${VERSION}"
  WriteRegStr HKCU "${KEY}" "DisplayIcon" "$INSTDIR\WinClip.exe"
  WriteRegStr HKCU "${KEY}" "UninstallString" '"$INSTDIR\Uninstall.exe"'
  CreateShortCut "$SMPROGRAMS\WinClip.lnk" "$INSTDIR\WinClip.exe" "--show"
  ; Migrate only login commands pointing at this installation.
  ReadRegStr $0 HKCU "Software\Microsoft\Windows\CurrentVersion\Run" "L2HCNative"
  ${If} $0 == '"$INSTDIR\L2HC.exe" --background'
  ${OrIf} $0 == '$INSTDIR\L2HC.exe --background'
  ${OrIf} $0 == '"$INSTDIR\L2HC.exe"'
  ${OrIf} $0 == '$INSTDIR\L2HC.exe'
  ${OrIf} $0 == '"$INSTDIR\ClipPatch.exe" --background'
  ${OrIf} $0 == '$INSTDIR\ClipPatch.exe --background'
  ${OrIf} $0 == '"$INSTDIR\ClipPatch.exe"'
  ${OrIf} $0 == '$INSTDIR\ClipPatch.exe'
    WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Run" "L2HCNative" '"$INSTDIR\WinClip.exe" --background'
  ${EndIf}
  Delete "$SMPROGRAMS\L2HC for FreeClip 2.lnk"
  Delete "$INSTDIR\L2HC.exe"
  Delete "$INSTDIR\signal.ico"
  Delete "$SMPROGRAMS\Clip Patch.lnk"
  Delete "$INSTDIR\ClipPatch.exe"
  Delete "$INSTDIR\clip-patch.ico"
deploy:
!ifdef RUST_TRAY
  DetailPrint "正在配置蓝牙驱动、虚拟耳机和音频连接任务，请确认 Windows 管理员提示…"
!else
  DetailPrint "正在配置 L2HC Audio 和 FreeClip 2 蓝牙驱动，请确认管理员提示…"
!endif
  StrCpy $0 1
  ExecWait '"$INSTDIR\WinClip.exe" --deploy $Target' $0
!ifdef RUST_TRAY
  ${If} $0 == 536870913
    DetailPrint "驱动已安装。Windows 未允许配置音频连接任务，若耳机无法连接，请重新运行安装程序。"
    StrCpy $0 0
  ${EndIf}
!endif
  ${If} $0 != 0
    SetErrorLevel $0
    ${If} $0 == 3010
      MessageBox MB_OK "需要重新启动 Windows 才能完成驱动切换。" /SD IDOK
    ${ElseIf} $0 == 1223
      MessageBox MB_RETRYCANCEL "管理员授权已取消。要重试驱动安装吗？" /SD IDCANCEL IDRETRY deploy
    ${Else}
      MessageBox MB_ICONEXCLAMATION|MB_OK "已安装管理程序，但驱动配置失败（$0）。请检查 FreeClip 2 配对、本次启动设置和管理员授权。可重新运行安装程序或在设置中卸载。" /SD IDOK
    ${EndIf}
    Abort "驱动尚未就绪，管理程序已保留。"
  ${EndIf}
  SetErrorLevel 0
  IfSilent background
  Exec '"$INSTDIR\WinClip.exe" --show'
  Goto launched
background:
  Exec '"$INSTDIR\WinClip.exe" --background'
launched:
!endif
SectionEnd

Section "Uninstall"
  !insertmacro CloseTray
  StrCpy $0 1
  ${If} $PurgeFlag != ""
    DetailPrint "正在恢复原厂驱动，清理未使用的驱动包、设置和日志…"
  ${EndIf}
  ; Older installations can have a current player under its previous name.
  ${If} ${FileExists} "$INSTDIR\WinClip.exe"
    ExecWait '"$INSTDIR\WinClip.exe" --remove$PurgeFlag' $0
  ${ElseIf} ${FileExists} "$INSTDIR\L2HC.exe"
    ExecWait '"$INSTDIR\L2HC.exe" --remove$PurgeFlag' $0
  ${ElseIf} ${FileExists} "$INSTDIR\ClipPatch.exe"
    ExecWait '"$INSTDIR\ClipPatch.exe" --remove$PurgeFlag' $0
  ${EndIf}
  ${If} $0 != 0
    SetErrorLevel $0
    ${If} $0 == 3010
      Abort "请重启 Windows 后重新卸载，已保留程序。"
    ${EndIf}
    Abort "卸载未完成（$0），已保留程序，请检查管理员授权、驱动占用和设置文件后重试。"
  ${EndIf}
  ${If} $PurgeFlag != ""
    ; Empty directories only. Never recurse into user backups or pairing data.
    RMDir "$LOCALAPPDATA\WinClip"
    DetailPrint "清理完成。Windows 可能需要重启才能移除待删除的驱动服务。"
  ${EndIf}
  Delete "$SMPROGRAMS\WinClip.lnk"
  Delete "$SMPROGRAMS\L2HC for FreeClip 2.lnk"
  Delete "$SMPROGRAMS\Clip Patch.lnk"
  System::Call 'shell32::SHChangeNotify(i 0x1000, i 0x0005, w "$SMPROGRAMS", p 0)'
  DeleteRegKey HKCU "${KEY}"
  Delete "$INSTDIR\build\native\install\l2hc-install.exe"
  Delete "$INSTDIR\build\native\bth\package\L2hcBth.inf"
  Delete "$INSTDIR\build\native\bth\package\L2hcBth.cat"
  Delete "$INSTDIR\build\native\bth\package\L2hcBth.sys"
  Delete "$INSTDIR\build\audio\package\L2hcAudio.inf"
  Delete "$INSTDIR\build\audio\package\L2hcAudio.cat"
  Delete "$INSTDIR\build\audio\package\L2hcAudio.sys"
  RMDir "$INSTDIR\build\native\install"
  RMDir "$INSTDIR\build\native\bth\package"
  RMDir "$INSTDIR\build\native\bth"
  RMDir "$INSTDIR\build\native"
  RMDir "$INSTDIR\build\audio\package"
  RMDir "$INSTDIR\build\audio"
  RMDir "$INSTDIR\build"
  Delete "$INSTDIR\WinClip.exe"
  Delete "$INSTDIR\L2HC.exe"
  Delete "$INSTDIR\ClipPatch.exe"
  Delete "$INSTDIR\signal.ico"
  Delete "$INSTDIR\clip-patch.ico"
  Delete "$INSTDIR\Qt6Core.dll"
  Delete "$INSTDIR\Qt6Gui.dll"
  Delete "$INSTDIR\Qt6Widgets.dll"
  Delete "$INSTDIR\winclip.ico"
  Delete "$INSTDIR\platforms\qwindows.dll"
  Delete "$INSTDIR\styles\qmodernwindowsstyle.dll"
  Delete "$INSTDIR\imageformats\qico.dll"
  Delete "$INSTDIR\qt-notices\LGPL-3.0-only.txt"
  Delete "$INSTDIR\qt-notices\GPL-3.0-only.txt"
  Delete "$INSTDIR\qt-notices\Qt.txt"
  Delete "$INSTDIR\qt-notices\ThirdParty.txt"
  Delete "$INSTDIR\qt-notices\qtbase-6.10.2.cdx.json"
  RMDir "$INSTDIR\platforms"
  RMDir "$INSTDIR\styles"
  RMDir "$INSTDIR\imageformats"
  RMDir "$INSTDIR\qt-notices"
  Delete "$INSTDIR\LICENSE"
  Delete "$INSTDIR\Rust-LICENSES.txt"
  Delete "$INSTDIR\LICENSE-BlueCaster.txt"
  Delete "$INSTDIR\SECURITY.md"
  Delete "$INSTDIR\THIRD_PARTY_NOTICES.md"
  Delete "$INSTDIR\SysVAD-LICENSE.txt"
  Delete "$INSTDIR\Uninstall.exe"
  RMDir "$INSTDIR"
SectionEnd
