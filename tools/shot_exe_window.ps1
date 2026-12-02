# 启动正式 exe，等待 WebView2 顶层窗口出现并截图，然后结束进程树。
$ErrorActionPreference = "Stop"
Add-Type -AssemblyName System.Drawing
Add-Type -TypeDefinition @"
using System;
using System.Text;
using System.Runtime.InteropServices;
public class WindowProbe {
  public delegate bool EnumProc(IntPtr hWnd, IntPtr lParam);
  [DllImport("user32.dll")] public static extern bool EnumWindows(EnumProc cb, IntPtr lParam);
  [DllImport("user32.dll", CharSet=CharSet.Unicode)] public static extern int GetWindowText(IntPtr hWnd, StringBuilder text, int max);
  [DllImport("user32.dll")] public static extern bool IsWindowVisible(IntPtr hWnd);
  [DllImport("user32.dll")] public static extern bool GetWindowRect(IntPtr hWnd, out RECT rect);
  [DllImport("user32.dll")] public static extern uint GetWindowThreadProcessId(IntPtr hWnd, out uint pid);
  [DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr hWnd);
  [DllImport("user32.dll")] public static extern bool BringWindowToTop(IntPtr hWnd);
  [DllImport("user32.dll")] public static extern bool ShowWindow(IntPtr hWnd, int cmd);
  public struct RECT { public int Left, Top, Right, Bottom; }
}
"@

function Get-VisibleWindows {
  $list = New-Object System.Collections.ArrayList
  $callback = [WindowProbe+EnumProc]{
    param([IntPtr]$hwnd, [IntPtr]$lparam)
    if ([WindowProbe]::IsWindowVisible($hwnd)) {
      $sb = New-Object System.Text.StringBuilder 512
      [void][WindowProbe]::GetWindowText($hwnd, $sb, 512)
      $title = $sb.ToString()
      if ($title.Length -gt 0) {
        $rect = New-Object WindowProbe+RECT
        [void][WindowProbe]::GetWindowRect($hwnd, [ref]$rect)
        $ownerPid = 0
        [void][WindowProbe]::GetWindowThreadProcessId($hwnd, [ref]$ownerPid)
        [void]$list.Add([pscustomobject]@{
          Handle = $hwnd
          Title = $title
          Pid = $ownerPid
          Left = $rect.Left
          Top = $rect.Top
          Width = $rect.Right - $rect.Left
          Height = $rect.Bottom - $rect.Top
        })
      }
    }
    return $true
  }
  [void][WindowProbe]::EnumWindows($callback, [IntPtr]::Zero)
  return $list
}

$exe = "F:\wyb\Hi deepseek harness\rocket_engine\RocketEngine_v19.exe"
$out = "F:\wyb\Hi deepseek harness\re_build\exe_window.png"
Get-Process -Name RocketEngine_v19 -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue
Get-Process -Name msedgewebview2 -ErrorAction SilentlyContinue | Where-Object { $_.StartTime -gt (Get-Date).AddMinutes(-10) } | Stop-Process -Force -ErrorAction SilentlyContinue

$proc = Start-Process -FilePath $exe -ArgumentList @("--port", "8772", "--no-token") -PassThru
"launcher_pid=$($proc.Id)"
$healthy = $false
for ($i = 0; $i -lt 30; $i++) {
  Start-Sleep -Seconds 1
  try {
    $health = Invoke-RestMethod http://127.0.0.1:8772/api/health -TimeoutSec 2
    $healthy = $true
    "health_ok after=$($i + 1)s version=$($health.version)"
    break
  } catch { }
}
if (-not $healthy) { "health_failed"; exit 1 }

# WebView2 在低内存机器上初始化较慢；轮询等待 v19.0 主窗口真正出现。
$target = $null
$deadline = (Get-Date).AddSeconds(45)
while ((Get-Date) -lt $deadline) {
  $windows = Get-VisibleWindows
  $target = $windows | Where-Object {
    $_.Title -like "*v19.0*" -and $_.Width -ge 800 -and $_.Height -ge 500
  } | Select-Object -First 1
  if ($target) { break }
  Start-Sleep -Seconds 2
}

"--- rocket windows ---"
$windows | Where-Object { $_.Title -like "*v19.0*" } |
  Format-Table Title, Pid, Left, Top, Width, Height -AutoSize |
  Out-String -Width 220 | Write-Output

if (-not $target) {
  "no_target_window"
  Get-Process msedgewebview2 -ErrorAction SilentlyContinue |
    Select-Object Id, MainWindowTitle, @{n = "MB"; e = { [math]::Round($_.WorkingSet64 / 1MB) }} |
    Format-Table -AutoSize | Out-String | Write-Output
  & taskkill /PID $proc.Id /T /F 2>&1 | Out-String | Write-Output
  exit 1
}

"target_title=$($target.Title) pid=$($target.Pid) rect=$($target.Left),$($target.Top) $($target.Width)x$($target.Height)"
[void][WindowProbe]::ShowWindow($target.Handle, 9)
[void][WindowProbe]::BringWindowToTop($target.Handle)
[void][WindowProbe]::SetForegroundWindow($target.Handle)
Start-Sleep -Seconds 6
$bmp = New-Object System.Drawing.Bitmap($target.Width, $target.Height)
$graphics = [System.Drawing.Graphics]::FromImage($bmp)
$graphics.CopyFromScreen($target.Left, $target.Top, 0, 0, $bmp.Size)
$bmp.Save($out, [System.Drawing.Imaging.ImageFormat]::Png)
$graphics.Dispose()
$bmp.Dispose()
"saved $out"

"--- webview processes ---"
Get-Process -Name msedgewebview2 -ErrorAction SilentlyContinue |
  Select-Object -First 8 Id, MainWindowTitle, @{n = "MB"; e = { [math]::Round($_.WorkingSet64 / 1MB) }} |
  Format-Table -AutoSize | Out-String | Write-Output

& taskkill /PID $proc.Id /T /F 2>&1 | Out-String | Write-Output
