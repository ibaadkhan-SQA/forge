param([string]$Id, [int[]]$Roles = @(0,1,2))
if (-not ('Pol' -as [type])) {
Add-Type @'
using System;using System.Runtime.InteropServices;
[Guid("f8679f50-850a-41cf-9c72-430f290290c8"),InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
public interface IPolicyConfig{int a();int b();int c();int d();int e();int f();int g();int h();int i();int j();
int SetDefaultEndpoint([MarshalAs(UnmanagedType.LPWStr)]string id,int role);}
[ComImport,Guid("870af99c-171d-4f9e-af0d-e63df40c2bc9")]public class PolClient{}
public static class Pol{public static int Set(string id,int role){return ((IPolicyConfig)new PolClient()).SetDefaultEndpoint(id,role);}}
'@
}
foreach ($r in $Roles) { "role $r result $([Pol]::Set($Id,$r))" }
