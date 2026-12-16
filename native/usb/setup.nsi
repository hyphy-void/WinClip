Unicode true
RequestExecutionLevel admin
!include "MUI2.nsh"
!include "LogicLib.nsh"
!include "x64.nsh"
!define DEST "$PROGRAMFILES64\WinClipUSB"
!define KEY "Software\Microsoft\Windows\CurrentVersion\Uninstall\WinClipUSB"
!ifdef SHARED_USB
  !define PRODUCT "WinClip"
  !ifdef SHARED_CANDIDATE
    !define SOURCE_DIR "${SHARED_CANDIDATE}"
  !else
    !define SOURCE_DIR "${ROOT}\build\shared-usb"
  !endif
!else
  !define PRODUCT "WinClip 镜像版"
  !define SOURCE_DIR "${ROOT}\build\user-mode"
!endif
!define LINK "$SMPROGRAMS\${PRODUCT}.lnk"
!define HELPER "$INSTDIR\usb\winclip-usb.exe"

Name "${PRODUCT}"
VIProductVersion "${VERSION}.0"
VIAddVersionKey /LANG=2052 "ProductVersion" "${VERSION}"
VIAddVersionKey /LANG=2052 "ProductName" "WinClip"
VIAddVersionKey /LANG=2052 "FileDescription" "${PRODUCT} 安装程序"
VIAddVersionKey /LANG=2052 "FileVersion" "${VERSION}"
VIAddVersionKey /LANG=2052 "LegalCopyright" "Copyright (c) 2026 darakcheeff"
OutFile "${OUTFILE}"
!ifdef AUDIT_UNINSTALLER
  !uninstfinalize 'pwsh -NoProfile -NonInteractive -File "${ROOT}\native\usb\check-version.ps1" -Path "%1" -ExportTo "${AUDIT_UNINSTALLER}"' = 0
!endif
InstallDir "${DEST}"
AllowSkipFiles off
!define MUI_ICON "${ROOT}\native\desktop\winclip.ico"
!define MUI_UNICON "${ROOT}\native\desktop\winclip.ico"
!define MUI_WELCOMEPAGE_TITLE "安装 ${PRODUCT}"
!ifdef SHARED_USB
Var RestartHint
!define PREREQ "$INSTDIR\winclip-prerequisite.exe"
!define USBIP_SETUP "$INSTDIR\USBip-Setup.exe"
!define MUI_WELCOMEPAGE_TEXT "仅支持 MediaTek MT6639（0489:E110）。请先退出 WinClip，在 Windows 中仅配对一副 FreeClip 或 FreeClip 2。一代的播放兼容性待验证。$\r$\n$\r$\n如未安装 USBip，将从 GitHub 下载并验证官方 USBip 0.9.8.1 x64 安装程序，安装客户端、虚拟 USB 驱动和运行库。首次安装后需手动重启电脑。$\r$\n$\r$\n安装将注册按需运行的管理员任务，用于切换和恢复蓝牙驱动。切换时其他蓝牙设备会短暂断开，请备好非蓝牙键鼠。"
!else
!define MUI_WELCOMEPAGE_TEXT "请先退出其他 WinClip 版本，并在 Windows 中仅配对一副 FreeClip 或 FreeClip 2。一代的播放兼容性待验证。仅支持 MediaTek MT6639（0489:E110）。$\r$\n$\r$\n安装会为这块适配器注册按需运行的管理员任务，供 WinClip 切换到微软 WinUSB 和恢复原厂驱动。无需安装 WinClip 内核驱动。$\r$\n$\r$\n播放时独占适配器，其他蓝牙设备会断开。请准备非蓝牙键鼠。原扬声器也可能同时发声，请先调低音量。"
!endif
!insertmacro MUI_PAGE_WELCOME
!insertmacro MUI_PAGE_INSTFILES
!define MUI_FINISHPAGE_TITLE "已安装 ${PRODUCT}"
!ifdef SHARED_USB
!define MUI_FINISHPAGE_TEXT "$RestartHint暂停播放，打开「${PRODUCT}」。Windows 连上耳机后将自动启动 L2HC。在 Windows 音量合成器中为应用选择名称带有 (L2HC) 的耳机。$\r$\n$\r$\n默认输出由 Windows 管理。开启共享、结束共享或退出服务时，其他蓝牙设备会短暂断开。"
!define MUI_UNCONFIRMPAGE_TEXT_TOP "请先停止 L2HC 并退出 WinClip。卸载会移除本版本的按需任务、程序文件和开始菜单快捷方式，保留配对、设置、日志和单独安装的 usbip-win2。"
!else
!define MUI_FINISHPAGE_TEXT "请从开始菜单打开「${PRODUCT}」，点击「连接耳机」开始镜像。$\r$\n$\r$\n关闭窗口后程序仍在托盘运行。要恢复 Windows 蓝牙，请点击「停止镜像」或从托盘退出服务。"
!define MUI_UNCONFIRMPAGE_TEXT_TOP "请先停止镜像并退出 WinClip。卸载会移除镜像版的按需任务、程序文件和开始菜单快捷方式，保留配对、设置和日志。"
!endif
!insertmacro MUI_PAGE_FINISH
!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES
!insertmacro MUI_LANGUAGE "SimpChinese"

; Generate a fixed manifest at build time. Never read deletion paths from an
; installed text file. Deepest children precede their parent directories.
!tempfile PAYLOAD
!cd "${SOURCE_DIR}"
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
!ifdef SHARED_USB
Function EnsureUSBip
  nsExec::ExecToLog '"${HELPER}" preflight'
  Pop $0
  ${If} $0 != 0
    Abort "请确认仅有一个受支持的 MT6639 适配器，并恢复原厂蓝牙驱动。"
  ${EndIf}
  DetailPrint "正在检查 USBip 客户端和驱动…"
  nsExec::ExecToLog '"${PREREQ}" check'
  Pop $0
  ${If} $0 == 10
    DetailPrint "正在从 GitHub 下载 USBip 0.9.8.1 x64 并校验 SHA-256 和数字签名…"
    nsExec::ExecToLog '"${PREREQ}" download'
    Pop $0
    ${If} $0 != 0
      Abort "USBip 下载或验证失败。请检查网络和系统证书后重试。"
    ${EndIf}
    ; Recheck after download. Never let the upstream installer upgrade or
    ; automatically uninstall an existing, possibly unrelated installation.
    nsExec::ExecToLog '"${PREREQ}" check'
    Pop $0
    ${If} $0 != 10
      Abort "USBip 安装状态已变化，请重新运行安装程序。"
    ${EndIf}
    DetailPrint "正在安装 USBip 客户端和驱动…"
    StrCpy $1 "/SILENT"
    IfSilent 0 +2
      StrCpy $1 "/VERYSILENT /SUPPRESSMSGBOXES"
    ClearErrors
    ExecWait '"${USBIP_SETUP}" $1 /TYPE=compact /TASKS="vcredist" /DIR="$PROGRAMFILES64\USBip" /NORESTART /RESTARTEXITCODE=3010' $0
    IfErrors 0 +2
      Abort "无法启动 USBip 安装程序。"
    Delete "${USBIP_SETUP}"
    ${If} $0 != 0
    ${AndIf} $0 != 3010
      Abort "USBip 安装未完成（$0）。请检查系统中的 USBip 安装状态。"
    ${EndIf}
    StrCpy $RestartHint "已安装 USBip，请先保存工作并手动重启电脑。$\r$\n$\r$\n"
    nsExec::ExecToLog '"${PREREQ}" check'
    Pop $0
    ${If} $0 != 0
      Abort "尚未检测到完整的 USBip 客户端和驱动，请重启电脑后重试。"
    ${EndIf}
  ${ElseIf} $0 != 0
    Abort "现有 USBip 与要求不符，已保留原安装。请检查默认目录下的 USBip 0.9.8.1 x64 客户端、签名和驱动。"
  ${EndIf}
  Delete "${PREREQ}"
FunctionEnd
!endif

Section
  !insertmacro Prepare
  ClearErrors
  ReadRegStr $0 HKLM "${KEY}" "InstallLocation"
  IfErrors +2
    Abort "请先从托盘退出 WinClip，然后在 Windows「已安装的应用」中卸载旧版。"
  IfFileExists "${LINK}" 0 +2
    Abort "开始菜单已存在同名快捷方式，请先检查现有安装。"
  !ifdef SHARED_USB
    ; Older installers created a per-user shortcut. Leave it to their uninstaller.
    SetShellVarContext current
    IfFileExists "${LINK}" 0 +2
      MessageBox MB_OK|MB_ICONINFORMATION "当前用户的开始菜单已有 WinClip 快捷方式，可能仍会打开旧版。安装后可从 $INSTDIR\WinClip.exe 启动新版。" /SD IDOK
    SetShellVarContext all
  !endif
  ; Require a new directory inheriting the protected Program Files ACL.
  System::Call 'kernel32::CreateDirectoryW(w "$INSTDIR", p 0) i.r0'
  ${If} $0 == 0
    Abort "无法创建独立目录 $INSTDIR。请先卸载旧版 WinClip。安装程序不会覆盖已有目录。"
  ${EndIf}
  StrCpy $Created 1
  ClearErrors
  SetOutPath "$INSTDIR"
  File /r "${SOURCE_DIR}\*"
  SetOutPath "$INSTDIR\usb"
  File "${ROOT}\build\usb-session\Release\winclip-usb.exe"
  SetOutPath "$INSTDIR"
  !ifdef SHARED_USB
    File "${ROOT}\build\usb-session\Release\winclip-prerequisite.exe"
    IfErrors 0 +2
      Abort "无法解压安装文件。"
    Call EnsureUSBip
    ClearErrors
  !endif
  WriteUninstaller "$INSTDIR\Uninstall.exe"
  WriteRegStr HKLM "${KEY}" "DisplayName" "${PRODUCT}"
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
  !ifdef SHARED_USB
    ${If} $RestartHint != ""
      SetErrorLevel 3010
    ${EndIf}
  !endif
SectionEnd

Function .onInstFailed
  ${If} $Created == 1
    !ifdef SHARED_USB
      Delete "${USBIP_SETUP}"
      Delete "${PREREQ}"
    !endif
    !insertmacro DeletePayload
  ${EndIf}
FunctionEnd

Section "Uninstall"
  !insertmacro Prepare
  ReadRegStr $0 HKLM "${KEY}" "InstallLocation"
  ${If} $0 != $INSTDIR
    Abort "未找到匹配的 WinClip 安装记录，已保留程序。"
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
