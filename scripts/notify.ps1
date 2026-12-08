# Shows a Windows notification. Clicking it opens -Link (a file:/// or https:// address).
# Called by orchestrator.py at the end of each run. Uses Windows' built-in notifications,
# so nothing needs installing.
param(
    [Parameter(Mandatory)] [string] $Title,
    [Parameter(Mandatory)] [string] $Message,
    [string] $Link = ""
)

[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] | Out-Null
[Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom.XmlDocument, ContentType = WindowsRuntime] | Out-Null

function ConvertTo-XmlText($text) {
    [System.Security.SecurityElement]::Escape($text)
}

$launch = ""
if ($Link) {
    $launch = " activationType=`"protocol`" launch=`"$(ConvertTo-XmlText $Link)`""
}
$xml = "<toast$launch><visual><binding template=`"ToastGeneric`">" +
       "<text>$(ConvertTo-XmlText $Title)</text><text>$(ConvertTo-XmlText $Message)</text>" +
       "</binding></visual></toast>"

$document = New-Object Windows.Data.Xml.Dom.XmlDocument
$document.LoadXml($xml)
$toast = New-Object Windows.UI.Notifications.ToastNotification $document

# Windows only shows notifications from an app it knows; PowerShell's own id is always registered,
# so the notification is labelled "Windows PowerShell"
$appId = '{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\WindowsPowerShell\v1.0\powershell.exe'
[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier($appId).Show($toast)
