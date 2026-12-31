//----------------------------------------------------------------------
// 작업창 (MD-049) — 안에 WebView2 를 두고 서버의 /addin/word/native.html 을 엶
// - 우리 서버의 그 화면 말고는 아무 데도 갈 수 없음 (새 창 · 내려받기 · 권한 요청 · 개발자 도구 모두 막음)
// - 출입증은 화면에 주지 않고, 우리 서버로 가는 요청의 머리글에만 붙임
// - 출처 : https://learn.microsoft.com/en-us/microsoft-edge/webview2/concepts/security
//----------------------------------------------------------------------
using System;
using System.Drawing;
using System.IO;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Threading;
using System.Threading.Tasks;
using System.Windows.Forms;
using Microsoft.Web.WebView2.Core;

namespace MoaiWordAddin
{
    [ComVisible(true), Guid(ClassId), ProgId(ProgramId), ClassInterface(ClassInterfaceType.AutoDispatch)]
    public class GradePane : UserControl
    {
        public const string ClassId = "7C0A3E52-5E0B-4B0B-9C1E-0E6B7B0F4902";
        public const string ProgramId = "Moai.WordAddin.GradePane";
        private const string PagePath = "/addin/word/native.html";
        // 브라우저가 스스로 바깥에 접속하는 일들을 끔 (구성 요소 갱신 · 동기화 · 통계 등)
        private const string BrowserArguments = "--disable-background-networking --disable-component-update --disable-domain-reliability --disable-sync --no-pings " +
                                                "--disable-features=msSmartScreenProtection,OptimizationHints,Translate,msEdgeShoppingUI";

        private readonly Label notice = new Label { Dock = DockStyle.Fill, Padding = new Padding(12), Font = new Font("맑은 고딕", 10F), BackColor = Color.White };
        private CoreWebView2Controller controller;
        private CoreWebView2Environment environment;
        private ClientSettings settings;
        private WordBridge bridge;
        private string token = "";
        private bool isStarting;
        private bool isCertificateBad;

        public GradePane()
        {
            BackColor = Color.White;
            Controls.Add(notice);
        }

        //------------------------------------------------------------------
        // 처음 열기. 오류는 모두 안내 글로 (Word 로 내보내지 않음)
        //------------------------------------------------------------------
        internal async void Start(IDocumentAccess document)
        {
            isStarting = true;
            try
            {
                ShowNotice("등급 확인을 준비하고 있습니다…");
                settings = ClientSettings.Load();
                if (settings.ServerUrl == "")
                {
                    ShowNotice("서버 주소가 정해지지 않았거나 https 주소가 아닙니다. 관리자에게 문의하세요.");
                    return;
                }
                bridge = new WordBridge(document, settings.ServerUrl);
                if (SynchronizationContext.Current == null) SynchronizationContext.SetSynchronizationContext(new WindowsFormsSynchronizationContext());   // await 뒤에도 Word 화면 스레드에서
                await OpenBrowserAsync();
                await OpenPageAsync();
            }
            catch (WebView2RuntimeNotFoundException error)
            {
                AddinLog.Remember("WebView2", error);
                ShowNotice("화면을 보여 주는 구성 요소(Microsoft Edge WebView2 런타임)가 이 PC에 없습니다. 관리자에게 설치를 요청하세요.");
            }
            catch (Exception error)
            {
                AddinLog.Remember("작업창", error);
                ShowNotice("등급 확인 창을 열지 못했습니다. Word를 다시 켜도 같으면 관리자에게 문의하세요.");
            }
            finally { isStarting = false; }
        }

        // 닫았던 작업창을 다시 열 때 : 등록 상태를 다시 묻고 화면을 새로 엶
        internal async void Reload()
        {
            if (controller == null || isStarting) return;
            isStarting = true;
            try { await OpenPageAsync(); }
            catch (Exception error) { AddinLog.Remember("작업창", error); }
            finally { isStarting = false; }
        }

        private async Task OpenPageAsync()
        {
            token = await new Enrollment(settings, new TokenStore(ClientSettings.UserFolder, settings.ServerUrl)).GetTokenAsync();
            if (IsDisposed) return;
            isCertificateBad = false;
            controller.CoreWebView2.Navigate(settings.ServerUrl + PagePath);
        }

        //------------------------------------------------------------------
        // WebView2 준비
        //------------------------------------------------------------------
        private async Task OpenBrowserAsync()
        {
            string loaderFolder = Path.Combine(Path.GetDirectoryName(new Uri(Assembly.GetExecutingAssembly().CodeBase).LocalPath), "native", LoaderName());
            try { CoreWebView2Environment.SetLoaderDllFolderPath(loaderFolder); }
            catch (InvalidOperationException) { }        // 이미 불러옴 (둘째 문서 창)
            var options = new CoreWebView2EnvironmentOptions { AdditionalBrowserArguments = BrowserArguments, AllowSingleSignOnUsingOSPrimaryAccount = false };
            environment = await CoreWebView2Environment.CreateAsync(null, Path.Combine(ClientSettings.UserFolder, "WebView2"), options);
            controller = await environment.CreateCoreWebView2ControllerAsync(Handle);
            controller.Bounds = ClientRectangle;

            CoreWebView2 view = controller.CoreWebView2;
            view.Settings.AreDevToolsEnabled = false;
            view.Settings.AreDefaultContextMenusEnabled = false;
            view.Settings.AreBrowserAcceleratorKeysEnabled = false;
            view.Settings.AreHostObjectsAllowed = false;
            view.Settings.IsStatusBarEnabled = false;
            view.Settings.IsZoomControlEnabled = false;
            view.Settings.IsPasswordAutosaveEnabled = false;
            view.Settings.IsGeneralAutofillEnabled = false;
            view.Settings.IsReputationCheckingRequired = false;                       // 끄지 않으면 주소를 Microsoft 에 물어봄

            view.NavigationStarting += (sender, e) => { e.Cancel = !IsOurPage(e.Uri); };
            view.NewWindowRequested += (sender, e) => { e.Handled = true; };
            view.DownloadStarting += (sender, e) => { e.Cancel = true; };
            view.PermissionRequested += (sender, e) => { e.State = CoreWebView2PermissionState.Deny; };
            view.ServerCertificateErrorDetected += (sender, e) => { isCertificateBad = true; e.Action = CoreWebView2ServerCertificateErrorAction.Cancel; };   // '무시하고 계속' 을 보이지 않음
            view.NavigationCompleted += OnNavigationCompleted;
            view.WebMessageReceived += OnMessage;
            view.AddWebResourceRequestedFilter(settings.ServerUrl + "/addin/*", CoreWebView2WebResourceContext.All);
            view.WebResourceRequested += (sender, e) =>
            {
                if (token != "" && ClientSettings.IsSameOrigin(e.Request.Uri, settings.ServerUrl)) e.Request.Headers.SetHeader(Enrollment.DeviceHeader, token);
            };
        }

        private static string LoaderName()
        {
            if (RuntimeInformation.ProcessArchitecture == Architecture.Arm64) return "arm64";
            return Environment.Is64BitProcess ? "x64" : "x86";
        }

        private bool IsOurPage(string address)
        {
            return ClientSettings.IsSameOrigin(address, settings.ServerUrl) && new Uri(address).AbsolutePath == PagePath;
        }

        private void OnNavigationCompleted(object sender, CoreWebView2NavigationCompletedEventArgs e)
        {
            if (e.WebErrorStatus == CoreWebView2WebErrorStatus.OperationCanceled && !isCertificateBad) return;   // 우리가 막은 이동이거나 다시 열기
            if (e.IsSuccess) { notice.Visible = false; controller.IsVisible = true; return; }
            controller.IsVisible = false;
            AddinLog.Remember("화면 " + e.WebErrorStatus, new IOException());
            if (e.HttpStatusCode == 404) ShowNotice("서버가 이 프로그램을 지원하지 않습니다. 관리자에게 문의하세요.");
            else if (isCertificateBad)                // 연결을 끊었으므로 오류 종류에는 인증서라고 나오지 않음
                ShowNotice("서버의 인증서를 믿을 수 없어 연결하지 않았습니다. 사내 인증서가 이 PC에 등록돼 있는지 관리자에게 문의하세요.");
            else ShowNotice("서버에 연결하지 못했습니다. 네트워크를 확인하고 이 창을 닫았다가 다시 열어 주세요.");
        }

        private void OnMessage(object sender, CoreWebView2WebMessageReceivedEventArgs e)
        {
            AddinLog.Guard("메시지", () =>
            {
                string reply = bridge.Handle(e.Source, e.TryGetWebMessageAsString());
                if (reply != null) controller.CoreWebView2.PostWebMessageAsString(reply);
            });
        }

        private void ShowNotice(string text)
        {
            notice.Text = text;
            notice.Visible = true;
        }

        protected override void OnResize(EventArgs e)
        {
            base.OnResize(e);
            if (controller != null) controller.Bounds = ClientRectangle;
        }

        protected override void Dispose(bool disposing)
        {
            if (disposing && controller != null)
            {
                AddinLog.Guard("닫기", controller.Close);
                controller = null;
            }
            base.Dispose(disposing);
        }
    }
}
