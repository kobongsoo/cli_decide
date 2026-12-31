//----------------------------------------------------------------------
// Word 추가 기능의 입구 (MD-049)
// - Word 가 켜질 때 하는 일 : 단추를 알려 주는 것뿐. 서버 접속 · WebView2 는 단추를 처음 누를 때 시작
// - 등록 : MSI 가 HKLM\Software\Microsoft\Office\Word\Addins\Moai.WordAddin 과 아래 두 CLSID 를 씀
// - 출처 : cli_decide/specs/MD-049-addin-offline-installer
//----------------------------------------------------------------------
using System;
using System.Collections.Generic;
using System.Drawing;
using System.IO;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Windows.Forms;

namespace MoaiWordAddin
{
    // AutoDispatch : 리본이 OnGradeButton 같은 함수를 이름으로 찾음
    [ComVisible(true), Guid(ClassId), ProgId(ProgramId), ClassInterface(ClassInterfaceType.AutoDispatch)]
    public class ThisAddIn : IDTExtensibility2, IRibbonExtensibility, ICustomTaskPaneConsumer
    {
        public const string ClassId = "7C0A3E52-5E0B-4B0B-9C1E-0E6B7B0F4901";
        public const string ProgramId = "Moai.WordAddin";
        private const string PaneTitle = "문서 등급 확인";
        private const int PaneWidth = 360;                       // 화면 배율 100% 기준

        private object word;                                     // Word.Application
        private object paneFactory;                              // Office.ICTPFactory
        private readonly Dictionary<int, object> panes = new Dictionary<int, object>();   // {문서 창 번호(Hwnd): 작업창}

        //------------------------------------------------------------------
        // Office 가 부르는 입구
        //------------------------------------------------------------------
        public void OnConnection(object application, int connectMode, object addInInst, ref Array custom) { word = application; }
        public void OnDisconnection(int removeMode, ref Array custom) { AddinLog.Guard("끝내기", Forget); }
        public void OnAddInsUpdate(ref Array custom) { }
        public void OnStartupComplete(ref Array custom) { }
        public void OnBeginShutdown(ref Array custom) { AddinLog.Guard("끝내기", Forget); }
        public void CTPFactoryAvailable(object ctpFactory) { paneFactory = ctpFactory; }

        public string GetCustomUI(string ribbonId)
        {
            string xml = "";
            AddinLog.Guard("리본", () =>
            {
                using (var reader = new StreamReader(OpenResource("GradeRibbon.xml"))) xml = reader.ReadToEnd();
            });
            return xml;
        }

        public object OnGetImage(object control)
        {
            object picture = null;
            AddinLog.Guard("아이콘", () => { using (var stream = OpenResource("icon-32.png")) picture = PictureConverter.ToPicture(new Bitmap(stream)); });
            return picture;
        }

        public void OnGradeButton(object control)
        {
            try { ShowPane(); }
            catch (Exception error)
            {
                AddinLog.Remember("작업창", error);
                MessageBox.Show("등급 확인 창을 열지 못했습니다. 문서를 연 뒤 다시 눌러 주세요. 계속되면 [문서 등급] 오른쪽 아래 단추의 진단 정보를 관리자에게 보내 주세요.",
                                PaneTitle, MessageBoxButtons.OK, MessageBoxIcon.Warning);
            }
        }

        public void OnDiagnosticsButton(object control)
        {
            AddinLog.Guard("진단", () => { using (var form = new DiagnosticsForm(Late.Text(word, "Version"))) form.ShowDialog(); });
        }

        //------------------------------------------------------------------
        // 지금 문서 창의 작업창을 보임 (없거나 닫힌 창의 것이면 새로 만듦)
        // => Word 는 문서마다 창이 따로라서 작업창도 창마다 하나씩 둠
        //------------------------------------------------------------------
        private void ShowPane()
        {
            object window = Late.Get(word, "ActiveWindow");
            int windowId = Convert.ToInt32(Late.Get(window, "Hwnd"));
            if (panes.TryGetValue(windowId, out object known))
            {
                try
                {
                    bool isVisible = Convert.ToBoolean(Late.Get(known, "Visible"));
                    Late.Set(known, "Visible", true);
                    // 닫았다가 다시 열면 웹 애드인처럼 처음부터 (승인 뒤 다시 열기도 이것으로 됨)
                    if (!isVisible) ((GradePane)Late.Get(known, "ContentControl")).Reload();
                    return;
                }
                catch (Exception error) { AddinLog.Remember("전 작업창", error); panes.Remove(windowId); }   // 창이 이미 닫힘
            }
            object pane = Late.Call(paneFactory, "CreateCTP", GradePane.ProgramId, PaneTitle, window);
            panes[windowId] = pane;
            var control = (GradePane)Late.Get(pane, "ContentControl");
            control.Start(new WordDocumentAccess(window));
            using (Graphics graphics = control.CreateGraphics()) Late.Set(pane, "Width", (int)(PaneWidth * graphics.DpiX / 96));
            Late.Set(pane, "Visible", true);
        }

        private void Forget()
        {
            panes.Clear();
            paneFactory = null;
            word = null;
        }

        private static Stream OpenResource(string name) { return Assembly.GetExecutingAssembly().GetManifestResourceStream(name); }

        // Bitmap → 리본이 받는 IPictureDisp
        private class PictureConverter : AxHost
        {
            private PictureConverter() : base("") { }
            internal static object ToPicture(Image image) { return GetIPictureDispFromPicture(image); }
        }
    }
}
