//----------------------------------------------------------------------
// MD-049 가짜 Word 로 처음부터 끝까지 — 설치된 추가 기능을 COM 으로 만들고 단추를 눌러 봄
// - 실행 : FakeWord.exe <결과 폴더> [quiet]   quiet 면 바깥으로 나가 보는 시험을 뺌 (바깥 접속을 셀 때)
//            (추가 기능이 MSI 로 설치돼 있고 서버가 켜져 있어야 함)
// - 진짜 Word 와 다른 점 : 창 · 문서가 가짜라 Word 화면 스레드 · 저장 · 보호된 보기는 확인하지 못함
//----------------------------------------------------------------------
using System;
using System.Collections;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Linq;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Text;
using System.Threading.Tasks;
using System.Web.Script.Serialization;
using System.Windows.Forms;

namespace FakeWord
{
    public sealed class FakeProperty
    {
        private readonly FakeProperties owner;
        public FakeProperty(FakeProperties owner, string name, object value) { this.owner = owner; Name = name; Value = value; }
        public string Name { get; private set; }
        public object Value { get; private set; }
        public void Delete() { owner.Items.Remove(this); }
    }

    public sealed class FakeProperties : IEnumerable
    {
        internal readonly List<FakeProperty> Items = new List<FakeProperty>();
        public IEnumerator GetEnumerator() { return Items.ToList().GetEnumerator(); }
        public void Add(string name, bool linkToContent, int type, object value)
        {
            if (Items.Any(item => item.Name == name) || ((string)value).Length > 255) throw new COMException("bad property");
            Items.Add(new FakeProperty(this, name, value));
        }
    }

    public sealed class FakeRange { public string Text { get; set; } }

    public sealed class FakeDocument
    {
        public string Name { get; set; } = "보고서.docx";
        public FakeRange Content { get; } = new FakeRange();
        public FakeProperties CustomDocumentProperties { get; } = new FakeProperties();
        public bool ReadOnly { get; set; }
        public bool Final { get; set; }
        public bool Saved { get; set; } = true;
        internal Dictionary<string, string> Values() { return CustomDocumentProperties.Items.ToDictionary(item => item.Name, item => (string)item.Value); }
    }

    public sealed class FakeWindow { public int Hwnd { get; set; } public FakeDocument Document { get; set; } }
    public sealed class FakeApplication { public FakeWindow ActiveWindow { get; set; } public string Version { get; } = "16.0(가짜)"; }

    public sealed class FakePane
    {
        private readonly Form form;
        public FakePane(Form form, object control) { this.form = form; ContentControl = control; }
        public object ContentControl { get; private set; }
        public bool Visible { get { return form.Visible; } set { form.Visible = value; } }
        public int Width { get { return form.ClientSize.Width; } set { form.ClientSize = new System.Drawing.Size(value, 760); } }
    }

    public sealed class FakeFactory
    {
        internal int CreatedCount;
        public object CreateCTP(string programId, string title, object window)
        {
            CreatedCount++;
            var control = (Control)Activator.CreateInstance(Type.GetTypeFromProgID(programId, true));   // 진짜 Word 도 ProgID 로 만듦
            var form = new Form { Text = title };
            control.Dock = DockStyle.Fill;
            form.Controls.Add(control);
            form.CreateControl();
            return new FakePane(form, control);
        }
    }

    internal static class Program
    {
        [UnmanagedFunctionPointer(CallingConvention.StdCall)]
        private delegate int GetCustomUI(IntPtr self, [MarshalAs(UnmanagedType.BStr)] string id, [MarshalAs(UnmanagedType.BStr)] out string xml);

        private static readonly Dictionary<string, object> report = new Dictionary<string, object>();
        private static string outputFolder;
        private static bool isQuiet;

        private static object Call(object target, string name, params object[] arguments) { return target.GetType().InvokeMember(name, BindingFlags.InvokeMethod, null, target, arguments); }

        // 작업창 안의 WebView2 (시험이라 안쪽 칸을 들여다봄)
        private static object View(object pane)
        {
            object control = ((FakePane)pane).ContentControl;
            object controller = control.GetType().GetField("controller", BindingFlags.NonPublic | BindingFlags.Instance).GetValue(control);
            return controller?.GetType().GetProperty("CoreWebView2").GetValue(controller);
        }

        private static async Task<string> Script(object pane, string code)
        {
            object view = View(pane);
            if (view == null) return "";
            string json = await (Task<string>)Call(view, "ExecuteScriptAsync", code);
            return Convert.ToString(new JavaScriptSerializer().DeserializeObject(json));
        }

        private static async Task<bool> WaitFor(object pane, string condition, int seconds = 15)
        {
            for (int i = 0; i < seconds * 5; i++)
            {
                if (await Script(pane, "Boolean(" + condition + ")") == "True") return true;
                await Task.Delay(200);
            }
            return false;
        }

        private static async Task Capture(object pane, string name)
        {
            object view = View(pane);
            MethodInfo capture = view.GetType().GetMethod("CapturePreviewAsync");
            using (var stream = File.Create(Path.Combine(outputFolder, name + ".png")))
                await (Task)capture.Invoke(view, new[] { Enum.ToObject(capture.GetParameters()[0].ParameterType, 0), stream });
        }

        private static async Task Confirm(object pane, string grade, string reason)
        {
            await Script(pane, "document.getElementById('check').click()");
            await WaitFor(pane, "!document.getElementById('result').hidden");
            await Capture(pane, "권고_" + grade);
            await Script(pane, "document.querySelector('input[value=" + grade + "]').click(); document.getElementById('reason').value='" + reason + "'; document.getElementById('confirm').click()");
            await WaitFor(pane, "/기록했습니다|기록하지 못했습니다|실패/.test(document.getElementById('message').textContent)");
        }

        private static string NoticeOf(object pane)
        {
            Control control = (Control)((FakePane)pane).ContentControl;
            return control.Controls.OfType<Label>().First().Text;
        }

        private static async Task Run()
        {
            // 1) Word 처럼 만들기
            var watch = Stopwatch.StartNew();
            object addin = Activator.CreateInstance(Type.GetTypeFromProgID("Moai.WordAddin", true));
            report["dll"] = addin.GetType().Assembly.Location;
            IntPtr unknown = Marshal.GetIUnknownForObject(addin);
            foreach (string id in new[] { "B65AD801-ABAF-11D0-BB8B-00A0C90F2744", "000C0396-0000-0000-C000-000000000046", "000C033E-0000-0000-C000-000000000046" })
            {
                Guid interfaceId = new Guid(id);
                Marshal.ThrowExceptionForHR(Marshal.QueryInterface(unknown, ref interfaceId, out IntPtr pointer));
                if (id.StartsWith("000C0396"))                       // 함수 표의 8번째(IUnknown 3 + IDispatch 4 다음)를 직접 부름
                {
                    IntPtr function = Marshal.ReadIntPtr(Marshal.ReadIntPtr(pointer), 7 * IntPtr.Size);
                    Marshal.ThrowExceptionForHR(Marshal.GetDelegateForFunctionPointer<GetCustomUI>(function)(pointer, "Microsoft.Word.Document", out string xml));
                    report["ribbon"] = xml.Contains("OnGradeButton");
                }
            }
            var first = new FakeWindow { Hwnd = 1, Document = new FakeDocument() };
            first.Document.Content.Text = "PROBS 0.05 0.9 0.05\r입찰 평가 글";
            first.Document.CustomDocumentProperties.Add("MSIP_Label_test_Name", false, 4, "일반");
            var word = new FakeApplication { ActiveWindow = first };
            var factory = new FakeFactory();
            object[] custom = { word, 1, null, new object[0] };
            Call(addin, "OnConnection", custom);
            Call(addin, "CTPFactoryAvailable", factory);
            report["start_ms"] = watch.ElapsedMilliseconds;
            report["icon"] = Call(addin, "OnGetImage", new object[] { null }) != null;
            report["webview_loaded_before_click"] = AppDomain.CurrentDomain.GetAssemblies().Any(item => item.GetName().Name.Contains("WebView2"));

            // 2) 단추 → 작업창
            watch.Restart();
            Call(addin, "OnGradeButton", new object[] { null });
            var panes = (IDictionary)addin.GetType().GetField("panes", BindingFlags.NonPublic | BindingFlags.Instance).GetValue(addin);
            object pane = panes[1];
            bool isOpen = await WaitFor(pane, "document.getElementById('starting').hidden || !/연결하고 있습니다/.test(document.getElementById('starting').textContent)");
            report["open_ms"] = watch.ElapsedMilliseconds;
            report["notice"] = isOpen ? "" : NoticeOf(pane);
            if (!isOpen) return;
            report["page_text"] = await Script(pane, "document.body.innerText");
            if (await Script(pane, "document.getElementById('work').hidden") == "True") { await Capture(pane, "첫화면"); return; }

            // 3) 낮춰서 확정
            await Confirm(pane, "O", "공개 예정");
            report["message"] = await Script(pane, "document.getElementById('message').textContent");
            report["current"] = await Script(pane, "document.getElementById('current').innerText");
            report["properties"] = first.Document.Values();
            report["saved_flag"] = first.Document.Saved;
            await Capture(pane, "확정뒤");

            // 4) 화면이 할 수 없는 일
            if (!isQuiet)
            {
                await Script(pane, "location.href = 'https://example.com/'; window.open('https://example.com/')");
                await Task.Delay(1500);
                report["still_ours"] = await Script(pane, "location.pathname");
                await Script(pane, "window.x = 'wait'; fetch('https://example.com/').then(() => { x = 'open'; }, () => { x = 'blocked'; })");
                await Task.Delay(1500);
                report["outside_fetch"] = await Script(pane, "x");
            }
            report["token_in_page"] = await Script(pane, "JSON.stringify(localStorage)");

            // 5) 둘째 문서 (읽기 전용) : 다른 작업창, 다른 문서
            var second = new FakeWindow { Hwnd = 2, Document = new FakeDocument { Name = "둘째.docx", ReadOnly = true } };
            second.Document.Content.Text = "PROBS 0.9 0.05 0.05\r둘째 글";
            word.ActiveWindow = second;
            Call(addin, "OnGradeButton", new object[] { null });
            object secondPane = panes[2];
            await WaitFor(secondPane, "!document.getElementById('work').hidden");
            await Confirm(secondPane, "C", "");
            report["second_message"] = await Script(secondPane, "document.getElementById('message').textContent");
            report["second_properties"] = second.Document.Values().Count;

            // 6) 첫 문서로 돌아가 닫았다 다시 열기 : 새로 만들지 않고 확정 등급이 보임
            word.ActiveWindow = first;
            ((FakePane)pane).Visible = false;
            Call(addin, "OnGradeButton", new object[] { null });
            await Task.Delay(300);
            await WaitFor(pane, "!document.getElementById('current').hidden");
            report["reopened"] = await Script(pane, "document.getElementById('current').innerText");
            report["pane_count"] = factory.CreatedCount;
            object[] end = { 0, new object[0] };
            Call(addin, "OnDisconnection", end);
        }

        [STAThread]
        private static int Main(string[] arguments)
        {
            outputFolder = arguments[0];
            isQuiet = arguments.Contains("quiet");
            Directory.CreateDirectory(outputFolder);
            report["bits"] = IntPtr.Size * 8;
            var main = new Form { Text = "가짜 Word", ShowInTaskbar = false, WindowState = FormWindowState.Minimized };
            main.Load += async (sender, e) =>
            {
                try { await Run(); }
                catch (Exception error) { report["error"] = error.ToString(); }
                main.Close();
            };
            Application.Run(main);
            File.WriteAllText(Path.Combine(outputFolder, "결과.json"), new JavaScriptSerializer().Serialize(report), Encoding.UTF8);
            return report.ContainsKey("error") ? 1 : 0;
        }
    }
}
