param(
    [Parameter(Mandatory=$true)][string]$Url,
    [Parameter(Mandatory=$true)][string]$Destination,
    [string]$Proxy = '',
    [long]$MaximumBytes = 600000000
)
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
$response = $null
$stream = $null
$output = $null
try {
    if (([Uri]$Url).Scheme -ne 'https') { throw 'Only HTTPS component sources are allowed.' }
    $request = [Net.HttpWebRequest]::Create($Url)
    $request.UserAgent = 'FrameDock/1.0.1'
    $request.Timeout = 30000
    $request.ReadWriteTimeout = 35000
    $request.KeepAlive = $false
    $request.ProtocolVersion = [Version]'1.1'
    $request.AllowAutoRedirect = $true
    $request.MaximumAutomaticRedirections = 10
    if ($Proxy) {
        if (([Uri]$Proxy).Scheme -notin @('http', 'https')) { throw 'This channel needs an HTTP proxy.' }
        $request.Proxy = [Net.WebProxy]::new($Proxy)
    } else {
        $request.Proxy = [Net.WebRequest]::DefaultWebProxy
    }
    $response = $request.GetResponse()
    if ($response.ResponseUri.Scheme -ne 'https') { throw 'The component source redirected away from HTTPS.' }
    if ($response.ContentLength -gt $MaximumBytes) { throw 'Component file is larger than expected.' }
    $stream = $response.GetResponseStream()
    $output = [IO.File]::Open($Destination, [IO.FileMode]::Create, [IO.FileAccess]::Write, [IO.FileShare]::Read)
    $buffer = New-Object byte[] 65536
    [long]$received = 0
    while (($count = $stream.Read($buffer, 0, $buffer.Length)) -gt 0) {
        $received += $count
        if ($received -gt $MaximumBytes) { throw 'Component file is larger than expected.' }
        $output.Write($buffer, 0, $count)
    }
    if ($response.ContentLength -gt 0 -and $received -ne $response.ContentLength) { throw 'The connection ended before the file was complete.' }
    exit 0
} catch {
    [Console]::Error.Write($_.Exception.Message)
    exit 1
} finally {
    if ($output) { $output.Dispose() }
    if ($stream) { $stream.Dispose() }
    if ($response) { $response.Dispose() }
}
