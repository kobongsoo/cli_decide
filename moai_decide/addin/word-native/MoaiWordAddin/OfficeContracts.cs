//----------------------------------------------------------------------
// Office 가 추가 기능을 부를 때 쓰는 COM 약속 3가지 (MD-049)
// - Office 개발 도구 · PIA 를 설치하지 않아도 빌드되도록 필요한 만큼만 직접 적음 (GUID 와 순서는 Office 가 정한 값이라 바꾸면 안 됨)
// - 출처 : https://learn.microsoft.com/en-us/dotnet/api/extensibility.idtextensibility2
//          https://learn.microsoft.com/en-us/dotnet/api/microsoft.office.core.iribbonextensibility
//          https://learn.microsoft.com/en-us/dotnet/api/microsoft.office.core.icustomtaskpaneconsumer
//----------------------------------------------------------------------
using System;
using System.Runtime.InteropServices;

namespace MoaiWordAddin
{
    // 추가 기능의 시작과 끝
    [ComImport, Guid("B65AD801-ABAF-11D0-BB8B-00A0C90F2744"), InterfaceType(ComInterfaceType.InterfaceIsDual)]
    public interface IDTExtensibility2
    {
        [DispId(1)] void OnConnection([In, MarshalAs(UnmanagedType.IDispatch)] object application, [In] int connectMode,
                                      [In, MarshalAs(UnmanagedType.IDispatch)] object addInInst, [In, MarshalAs(UnmanagedType.SafeArray, SafeArraySubType = VarEnum.VT_VARIANT)] ref Array custom);
        [DispId(2)] void OnDisconnection([In] int removeMode, [In, MarshalAs(UnmanagedType.SafeArray, SafeArraySubType = VarEnum.VT_VARIANT)] ref Array custom);
        [DispId(3)] void OnAddInsUpdate([In, MarshalAs(UnmanagedType.SafeArray, SafeArraySubType = VarEnum.VT_VARIANT)] ref Array custom);
        [DispId(4)] void OnStartupComplete([In, MarshalAs(UnmanagedType.SafeArray, SafeArraySubType = VarEnum.VT_VARIANT)] ref Array custom);
        [DispId(5)] void OnBeginShutdown([In, MarshalAs(UnmanagedType.SafeArray, SafeArraySubType = VarEnum.VT_VARIANT)] ref Array custom);
    }

    // 리본 단추 (XML 을 돌려줌)
    [ComImport, Guid("000C0396-0000-0000-C000-000000000046"), InterfaceType(ComInterfaceType.InterfaceIsDual)]
    public interface IRibbonExtensibility
    {
        [DispId(1)] [return: MarshalAs(UnmanagedType.BStr)] string GetCustomUI([In, MarshalAs(UnmanagedType.BStr)] string ribbonId);
    }

    // 작업창을 만드는 공장을 받음 (ICTPFactory 는 IDispatch 로만 씀)
    [ComImport, Guid("000C033E-0000-0000-C000-000000000046"), InterfaceType(ComInterfaceType.InterfaceIsDual)]
    public interface ICustomTaskPaneConsumer
    {
        [DispId(1)] void CTPFactoryAvailable([In, MarshalAs(UnmanagedType.IDispatch)] object ctpFactory);
    }
}
