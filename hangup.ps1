# Ends the WhatsApp call: by the button's name, else its usual spot, only if that spot is red.
Add-Type -AssemblyName UIAutomationClient,UIAutomationTypes,System.Drawing
Add-Type 'using System;using System.Runtime.InteropServices;public class H{[DllImport("user32.dll")]public static extern bool SetProcessDPIAware();[DllImport("user32.dll")]public static extern bool SetCursorPos(int x,int y);[DllImport("user32.dll")]public static extern void mouse_event(int f,int x,int y,int d,int e);}'
[void][H]::SetProcessDPIAware()
$A = [System.Windows.Automation.AutomationElement]
$buttons = New-Object System.Windows.Automation.PropertyCondition($A::ControlTypeProperty, [System.Windows.Automation.ControlType]::Button)
foreach ($w in $A::RootElement.FindAll('Children', [System.Windows.Automation.Condition]::TrueCondition)) {
    if ($w.Current.Name -notmatch 'WhatsApp') { continue }
    foreach ($btn in $w.FindAll('Descendants', $buttons)) {
        if ($btn.Current.Name -match '^(end call|leave call|hang up|end)$') {
            $btn.GetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern).Invoke()
            "ended by name"; exit
        }
    }
}
$bmp = New-Object System.Drawing.Bitmap 1,1
[System.Drawing.Graphics]::FromImage($bmp).CopyFromScreen(1268,793,0,0,$bmp.Size)
$c = $bmp.GetPixel(0,0)
if ($c.R -gt 180 -and $c.G -lt 100 -and $c.B -lt 120) {
    [H]::SetCursorPos(1288,793); [H]::mouse_event(2,0,0,0,0); [H]::mouse_event(4,0,0,0,0); "ended by position"
} else { "no hang-up button found"; exit 1 }
