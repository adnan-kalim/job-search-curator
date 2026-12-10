# Registers (or updates) the Windows scheduled task that runs the pipeline once a day.
# Run once from PowerShell:  powershell -ExecutionPolicy Bypass -File scripts\register_task.ps1
#
# The task fires when you sign in and whenever you unlock the laptop. This laptop
# usually sleeps rather than shutting down, and waking from sleep is an unlock, not a
# startup or a sign-in. orchestrator.py exits at once before 8:30 am or if today's run
# already finished, so only the first sign-in or unlock after 8:30 does any work.
# A daily 8:30 trigger covers a laptop that was unlocked earlier and is still in use.

$projectDir = Split-Path -Parent $PSScriptRoot
# pyw runs Python without opening a console window; output goes to data\watcher.log
$python = (Get-Command pyw.exe).Source
$user = "$env:USERDOMAIN\$env:USERNAME"
# Gives Wi-Fi time to connect after waking up
$delay = "PT2M"

$action = New-ScheduledTaskAction -Execute $python -Argument "orchestrator.py" -WorkingDirectory $projectDir

$atSignIn = New-ScheduledTaskTrigger -AtLogOn -User $user
$atSignIn.Delay = $delay

# New-ScheduledTaskTrigger has no unlock option, so build that trigger from its CIM class
$sessionTrigger = Get-CimClass -Namespace Root/Microsoft/Windows/TaskScheduler -ClassName MSFT_TaskSessionStateChangeTrigger
$atUnlock = New-CimInstance -CimClass $sessionTrigger -ClientOnly
$atUnlock.StateChange = 8   # 8 = session unlock
$atUnlock.UserId = $user
$atUnlock.Delay = $delay

# Doesn't wake the laptop: if it is asleep at 8:30, the next unlock runs it instead
$atMorning = New-ScheduledTaskTrigger -Daily -At "8:30am"

# IgnoreNew: an unlock during a run doesn't start a second one.
# RunOnlyIfNetworkAvailable: without Wi-Fi it doesn't start, and the next unlock tries again.
# 2 hours: 10 judge calls of up to 300 s each can approach an hour on a slow day.
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
    -RunOnlyIfNetworkAvailable -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Hours 2)

Register-ScheduledTask -TaskName "Job search curator" -Action $action -Trigger @($atSignIn, $atUnlock, $atMorning) `
    -Settings $settings -Force
