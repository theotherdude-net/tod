# Exercise the two real calls in PowerShell without starting a compiler.
$ErrorActionPreference = 'Stop'
$build = (Get-Command (Join-Path $PSScriptRoot 'build.ps1')).ScriptBlock.Ast
$target = 'x86_64-pc-windows-msvc'
$stage = 'C:\build with spaces\windows-setup'
function Invoke-CargoStep { $args }

$expected = @{
    clippy = @('--', '-D', 'warnings')
    rustc = @('--', '-Clink-arg=/MANIFEST:NO', "-Clink-arg=$stage\setup.res")
}
$missing = foreach ($tool in $expected.Keys) {
    $calls = @($build.FindAll({
        param($node)
        $node -is [System.Management.Automation.Language.CommandAst] -and
            $node.GetCommandName() -eq 'Invoke-CargoStep' -and $node.CommandElements[1].Value -eq $tool
    }, $true))
    if ($calls.Count -ne 1) { throw "Expected a single $tool call." }
    $received = & ([scriptblock]::Create($calls[0].Extent.Text))
    $tail = $received[-3..-1]
    if (Compare-Object $expected[$tool] $tail -SyncWindow 0 -CaseSensitive) { $tool }
}
if ($missing) { throw "Cargo $missing lost a compiler argument or the literal -- separator." }
Write-Output 'PASS clippy and rustc arguments through the PowerShell helper'
