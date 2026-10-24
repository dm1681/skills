# cc5run UI helper: press a dialog button or take a screenshot of the user's desktop.
# It must run inside the user's desktop session: cc5run.py starts it through a one-shot
# interactive scheduled task, because agent shells have no desktop (no windows, no screen).
# It writes one JSON result to -Out (UTF-8 with BOM, as Windows PowerShell writes it).
#
#   -Action press  : press button -Button in a CC5 window; with -Text, only in a window that
#                    shows that text (the nearest such button). Polls up to -Seconds, and stops
#                    early once -Heartbeat (the bridge's heartbeat file) is rewritten.
#   -Action snap   : screenshot of the virtual screen to -Screenshot, plus an inventory of the
#                    CC5 windows with their buttons and texts.
param(
    [ValidateSet("press", "snap")] [string]$Action = "press",
    [Parameter(Mandatory = $true)] [string]$Out,
    [string]$Text = "",
    [string]$Button = "Cancel",
    [int]$Seconds = 90,
    [string]$Heartbeat = "",
    [string]$Screenshot = "",
    [string]$Process = "CharacterCreator"
)
$ErrorActionPreference = "Continue"
Add-Type -AssemblyName UIAutomationClient, UIAutomationTypes
$A = [System.Windows.Automation.AutomationElement]
$T = [System.Windows.Automation.TreeScope]
$CT = [System.Windows.Automation.ControlType]
$started = Get-Date

function Save-Result($obj) {
    $obj | ConvertTo-Json -Depth 6 | Out-File -FilePath $Out -Encoding utf8
}

function Get-CC5Windows {
    $list = @()
    foreach ($p in (Get-Process $Process -ErrorAction SilentlyContinue)) {
        $cond = New-Object System.Windows.Automation.PropertyCondition($A::ProcessIdProperty, $p.Id)
        foreach ($w in $A::RootElement.FindAll($T::Children, $cond)) { $list += $w }
    }
    # dialogs first: they are small, and the main window's tree is large and slow to search
    return $list | Sort-Object { $_.Current.BoundingRectangle.Width * $_.Current.BoundingRectangle.Height }
}

function Find-Target($w) {
    $bc = New-Object System.Windows.Automation.AndCondition(
        (New-Object System.Windows.Automation.PropertyCondition($A::ControlTypeProperty, $CT::Button)),
        (New-Object System.Windows.Automation.PropertyCondition($A::NameProperty, $Button)))
    if (-not $Text) { return $w.FindFirst($T::Descendants, $bc) }
    $tc = New-Object System.Windows.Automation.PropertyCondition($A::ControlTypeProperty, $CT::Text)
    $hit = $null
    foreach ($tx in $w.FindAll($T::Descendants, $tc)) {
        if ($tx.Current.Name -like "*$Text*") { $hit = $tx; break }
    }
    if (-not $hit) { return $null }
    $walker = [System.Windows.Automation.TreeWalker]::ControlViewWalker
    $par = $walker.GetParent($hit)
    while ($par) {
        $b = $par.FindFirst($T::Descendants, $bc)
        if ($b) { return $b }
        $par = $walker.GetParent($par)
    }
    return $null
}

function Heartbeat-Fresh {
    if (-not $Heartbeat -or -not (Test-Path $Heartbeat)) { return $false }
    return (Get-Item $Heartbeat).LastWriteTime -gt $started
}

if ($Action -eq "press") {
    $res = @{ action = "press"; button = $Button; text = $Text; result = "not found"; windows = @() }
    $deadline = $started.AddSeconds($Seconds)
    while ((Get-Date) -lt $deadline) {
        $wins = Get-CC5Windows
        $res.windows = @($wins | ForEach-Object { $_.Current.Name })
        foreach ($w in $wins) {
            $b = Find-Target $w
            if ($b) {
                try {
                    $b.GetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern).Invoke()
                    $res.result = "pressed"
                    $res.window = $w.Current.Name
                } catch { $res.result = "invoke failed: $($_.Exception.Message)" }
                break
            }
        }
        if ($res.result -ne "not found") { break }
        if (Heartbeat-Fresh) { $res.result = "bridge heartbeat seen; no such dialog"; break }
        Start-Sleep -Seconds 3
    }
    $res.seconds = [int]((Get-Date) - $started).TotalSeconds
    Save-Result $res
    exit 0
}

# snap
Add-Type -AssemblyName System.Windows.Forms, System.Drawing
Add-Type @"
using System; using System.Runtime.InteropServices;
public class Cc5RunDpi { [DllImport("user32.dll")] public static extern bool SetProcessDPIAware(); }
"@
[Cc5RunDpi]::SetProcessDPIAware() | Out-Null
$res = @{ action = "snap"; screenshot = $Screenshot; windows = @() }
try {
    $b = [System.Windows.Forms.SystemInformation]::VirtualScreen
    $bmp = New-Object System.Drawing.Bitmap $b.Width, $b.Height
    $g = [System.Drawing.Graphics]::FromImage($bmp)
    $g.CopyFromScreen($b.Left, $b.Top, 0, 0, $bmp.Size)
    if ($Screenshot) { $bmp.Save($Screenshot) }
    $res.screen = "$($b.Width)x$($b.Height) at $($b.Left),$($b.Top)"
} catch { $res.screen = "screenshot failed: $($_.Exception.Message)" }
foreach ($w in (Get-CC5Windows)) {
    $r = $w.Current.BoundingRectangle
    $btn = @($w.FindAll($T::Descendants, (New-Object System.Windows.Automation.PropertyCondition($A::ControlTypeProperty, $CT::Button))) |
            Select-Object -First 40 | ForEach-Object { $_.Current.Name })
    $txt = @($w.FindAll($T::Descendants, (New-Object System.Windows.Automation.PropertyCondition($A::ControlTypeProperty, $CT::Text))) |
            Where-Object { $_.Current.Name } | Select-Object -First 30 | ForEach-Object { $_.Current.Name })
    $res.windows += @{ name = $w.Current.Name; class = $w.Current.ClassName; rect = "$($r.X),$($r.Y),$($r.Width),$($r.Height)";
                       buttons = $btn; texts = $txt }
}
Save-Result $res
