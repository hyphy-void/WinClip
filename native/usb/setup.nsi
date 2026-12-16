Unicode true
RequestExecutionLevel admin
!include "MUI2.nsh"
!include "LogicLib.nsh"
!include "x64.nsh"
!define DEST "$PROGRAMFILES64\WinClipUSB"
!define KEY "Software\Microsoft\Windows\CurrentVersion\Uninstall\WinClipUSB"
!define LINK "$SMPROGRAMS\WinClip 用户态版.lnk"
!define HELPER "$INSTDIR\usb\winclip-usb.exe"

Name "WinClip 用户态版"
VIProductVersion "${VERSION}.0"
VIAddVersionKey /LANG=2052 "ProductVersion" "${VERSION}"
VIAddVersionKey /LANG=2052 "ProductName" "WinClip 用户态版"
VIAddVersionKey /LANG=2052 "FileDescription" "WinClip 用户态版安装程序"
VIAddVersionKey /LANG=2052 "FileVersion" "${VERSION}"
VIAddVersionKey /LANG=2052 "LegalCopyright" "Copyright (c) 2026 darakcheeff"
OutFile "${OUTFILE}"
InstallDir "${DEST}"
AllowSkipFiles off
!define MUI_ICON "${ROOT}\native\desktop\winclip.ico"
!define MUI_UNICON "${ROOT}\native\desktop\winclip.ico"
!define MUI_WELCOMEPAGE_TITLE "安装 WinClip 用户态版"
!define MUI_WELCOMEPAGE_TEXT "请先退出其他 WinClip 版本，并在 Windows 中配对一副 FreeClip 2。仅支持 MediaTek MT6639（0489:E110）。$\r$\n$\r$\n安装会为这块适配器注册按需运行的管理员任务，供 WinClip 切换到微软 WinUSB 和恢复原厂驱动。无需安装 WinClip 内核驱动。$\r$\n$\r$\n播放时独占适配器，其他蓝牙设备会断开。请准备非蓝牙键鼠。原扬声器也可能同时发声，请先调低音量。"
!insertmacro MUI_PAGE_WELCOME
!insertmacro MUI_PAGE_INSTFILES
!define MUI_FINISHPAGE_TITLE "WinClip 用户态版已安装"
!define MUI_FINISHPAGE_TEXT "请从开始菜单打开「WinClip 用户态版」，点击「连接耳机」开始镜像。$\r$\n$\r$\n关闭窗口后程序仍在托盘运行。要恢复 Windows 蓝牙，请点击「停止镜像」或从托盘退出服务。"
!insertmacro MUI_PAGE_FINISH
!define MUI_UNCONFIRMPAGE_TEXT_TOP "请先停止镜像并退出 WinClip。卸载会移除用户态版的按需任务、程序文件和开始菜单快捷方式，保留配对、设置和日志。"
!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES
!insertmacro MUI_LANGUAGE "SimpChinese"

; Generate a fixed manifest at build time. Never read deletion paths from an
; installed text file. Deepest children precede their parent directories.
!tempfile PAYLOAD
!cd "${ROOT}\build\user-mode"
!system `pwsh -NoProfile -NonInteractive -Command "$ErrorActionPreference='Stop'; $root=(Get-Location).Path; Get-ChildItem -Recurse -Force | Sort-Object { $_.FullName.Length } -Descending | ForEach-Object { $p=$_.FullName.Substring($root.Length+1); if ($p.Contains([char]36) -or $_.Attributes.HasFlag([IO.FileAttributes]::ReparsePoint)) { throw $p }; $op=if ($_.PSIsContainer) { 'RMDir' } else { 'Delete' }; '!insertmacro Entry {0} {1}{2}{1}' -f $op,[char]34,$p }" > "${PAYLOAD}"` = 0
!cd "${ROOT}\native\usb"

!macro RequireSafePath Path
  System::Call 'kernel32::GetFileAttributesW(w "${Path}") i.r1'
  ${If} $1 != -1
    IntOp $1 $1 & 0x400
    ${If} $1 != 0
      Abort "安装路径包含重解析点，操作已停止。"
    ${EndIf}
  ${EndIf}
!macroend

!macro Entry Operation Relative
  !ifdef INSPECT
    !insertmacro RequireSafePath "$INSTDIR\${Relative}"
  !else
    ${Operation} "$INSTDIR\${Relative}"
  !endif
!macroend

!macro PayloadFiles
  !include /CHARSET=UTF8 "${PAYLOAD}"
  !insertmacro Entry Delete "usb\winclip-usb.exe"
  !insertmacro Entry Delete "Uninstall.exe"
!macroend

!macro Prepare
  SetErrorLevel 1
  ${IfNot} ${RunningX64}
    Abort "需要 64 位 Windows。"
  ${EndIf}
  SetRegView 64
  SetShellVarContext all
  ; Ignore /D and _?= overrides for every privileged file operation.
  StrCpy $INSTDIR "${DEST}"
  !insertmacro RequireSafePath "$PROGRAMFILES64"
  !insertmacro RequireSafePath "$INSTDIR"
  !insertmacro RequireSafePath "${LINK}"
  FindWindow $0 "L2HC.Native.Tray"
  ${If} $0 != 0
    Abort "请先从托盘退出 WinClip，等待蓝牙恢复后重试。"
  ${EndIf}
!macroend

!macro DeletePayload
  SetOutPath "$PROGRAMFILES64"
  Delete "${LINK}"
  !insertmacro PayloadFiles
  RMDir "$INSTDIR\usb"
  RMDir "$INSTDIR"
  DeleteRegKey HKLM "${KEY}"
!macroend

Var Created
Section
  !insertmacro Prepare
  ClearErrors
  ReadRegStr $0 HKLM "${KEY}" "InstallLocation"
  IfErrors +2
    Abort "请先卸载已安装的 WinClip 用户态版。"
  IfFileExists "${LINK}" 0 +2
    Abort "开始菜单已存在同名快捷方式，请先检查现有安装。"
  ; Require a new directory inheriting the protected Program Files ACL.
  System::Call 'kernel32::CreateDirectoryW(w "$INSTDIR", p 0) i.r0'
  ${If} $0 == 0
    Abort "无法创建独立目录 $INSTDIR。请先卸载旧的用户态版，不会覆盖已有目录。"
  ${EndIf}
  StrCpy $Created 1
  ClearErrors
  SetOutPath "$INSTDIR"
  File /r "${ROOT}\build\user-mode\*"
  SetOutPath "$INSTDIR\usb"
  File "${ROOT}\build\usb-session\Release\winclip-usb.exe"
  SetOutPath "$INSTDIR"
  WriteUninstaller "$INSTDIR\Uninstall.exe"
  WriteRegStr HKLM "${KEY}" "DisplayName" "WinClip 用户态版"
  WriteRegStr HKLM "${KEY}" "DisplayVersion" "${VERSION}"
  WriteRegStr HKLM "${KEY}" "DisplayIcon" "$INSTDIR\WinClip.exe"
  WriteRegStr HKLM "${KEY}" "InstallLocation" "$INSTDIR"
  WriteRegStr HKLM "${KEY}" "UninstallString" '"$INSTDIR\Uninstall.exe"'
  CreateShortCut "${LINK}" "$INSTDIR\WinClip.exe"
  IfErrors 0 +2
    Abort "无法写入程序文件或注册卸载信息。"
  DetailPrint "正在注册指定蓝牙适配器的按需任务…"
  nsExec::ExecToLog '"${HELPER}" install'
  Pop $0
  ${If} $0 != 0
    Abort "无法注册按需任务（$0）。请确认仅有一个支持的适配器，并检查原厂蓝牙驱动。"
  ${EndIf}
  StrCpy $Created 0
  SetErrorLevel 0
SectionEnd

Function .onInstFailed
  ${If} $Created == 1
    !insertmacro DeletePayload
  ${EndIf}
FunctionEnd

Section "Uninstall"
  !insertmacro Prepare
  ReadRegStr $0 HKLM "${KEY}" "InstallLocation"
  ${If} $0 != $INSTDIR
    Abort "未找到匹配的用户态版安装记录，已保留程序。"
  ${EndIf}
  !define INSPECT
  !insertmacro PayloadFiles
  !undef INSPECT
  SetOutPath "$INSTDIR"
  nsExec::ExecToLog '"${HELPER}" remove'
  Pop $0
  ${If} $0 != 0
    Abort "无法移除按需任务（$0）。请确认蓝牙已恢复并退出播放器，然后重试。已保留程序。"
  ${EndIf}
  !insertmacro DeletePayload
  SetErrorLevel 0
SectionEnd
!delfile "${PAYLOAD}"
