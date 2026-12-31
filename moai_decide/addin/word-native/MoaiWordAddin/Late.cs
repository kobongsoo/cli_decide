//----------------------------------------------------------------------
// Word 를 이름으로 부르기 (IDispatch) (MD-049) — 특정 Office 판의 PIA 에 묶이지 않게
// 호출 예시 :  string name = Late.Text(document, "Name");
//----------------------------------------------------------------------
using System;
using System.Reflection;

namespace MoaiWordAddin
{
    internal static class Late
    {
        internal static object Get(object target, string name, params object[] arguments) { return Invoke(target, name, BindingFlags.GetProperty, arguments); }
        internal static object Call(object target, string name, params object[] arguments) { return Invoke(target, name, BindingFlags.InvokeMethod, arguments); }
        internal static void Set(object target, string name, object value) { Invoke(target, name, BindingFlags.SetProperty, value); }
        internal static string Text(object target, string name) { return Convert.ToString(Get(target, name)); }

        private static object Invoke(object target, string name, BindingFlags kind, params object[] arguments)
        {
            try { return target.GetType().InvokeMember(name, kind | BindingFlags.Public | BindingFlags.Instance, null, target, arguments); }
            catch (TargetInvocationException error) when (error.InnerException != null) { throw error.InnerException; }
        }
    }
}
