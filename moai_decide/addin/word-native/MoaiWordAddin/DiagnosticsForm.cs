//----------------------------------------------------------------------
// [진단 정보] 창 (MD-049) — 직원 PC 에서 안 될 때 관리자에게 보낼 정보. 본문 · 문서 이름 · 출입증 · 등록 코드는 넣지 않음
//----------------------------------------------------------------------
using System;
using System.Drawing;
using System.Net.Http;
using System.Reflection;
using System.Security.Authentication;
using System.Threading.Tasks;
using System.Windows.Forms;
using Microsoft.Web.WebView2.Core;

namespace MoaiWordAddin
{
    internal sealed class DiagnosticsForm : Form
    {
        private readonly TextBox text = new TextBox { Multiline = true, ReadOnly = true, Dock = DockStyle.Fill, Font = new Font("맑은 고딕", 10F), ScrollBars = ScrollBars.Vertical };

        internal DiagnosticsForm(string wordVersion)
        {
            Text = "문서 등급 확인 - 진단 정보";
            Size = new Size(560, 320);
            StartPosition = FormStartPosition.CenterParent;
            MinimizeBox = MaximizeBox = false;
            var copy = new Button { Text = "복사", Dock = DockStyle.Bottom, Height = 36 };
            copy.Click += (sender, e) => AddinLog.Guard("복사", () => Clipboard.SetText(text.Text));
            Controls.Add(text);
            Controls.Add(copy);
            Load += async (sender, e) =>
            {
                text.Text = "확인하고 있습니다…";
                string report = await BuildReportAsync(ClientSettings.Load(), wordVersion);
                if (!IsDisposed) text.Text = report;
            };
        }

        internal static async Task<string> BuildReportAsync(ClientSettings settings, string wordVersion)
        {
            bool hasToken = new TokenStore(ClientSettings.UserFolder, settings.ServerUrl).Load() != "";
            return string.Join(Environment.NewLine,
                "프로그램 : " + Assembly.GetExecutingAssembly().GetName().Version,
                "Word : " + wordVersion + (Environment.Is64BitProcess ? " (64비트)" : " (32비트)"),
                "윈도우 : " + Environment.OSVersion.Version,
                "WebView2 : " + BrowserVersion(),
                "서버 주소 : " + (settings.ServerUrl == "" ? "없음 또는 틀림" : settings.ServerUrl) + " (" + settings.ServerUrlSource + ")",
                "서버 연결 : " + await CheckServerAsync(settings.ServerUrl),
                "이 PC의 출입증 : " + (hasToken ? "있음" : "없음") + " · 등록 코드 : " + (settings.EnrollCode == "" ? "없음" : "있음"),
                "마지막 오류 : " + AddinLog.LastError);
        }

        private static string BrowserVersion()
        {
            try { return CoreWebView2Environment.GetAvailableBrowserVersionString(); }
            catch (Exception error) { return "없음 (" + error.GetType().Name + ")"; }
        }

        private static async Task<string> CheckServerAsync(string serverUrl)
        {
            if (serverUrl == "") return "확인 안 함";
            try
            {
                using (var client = new HttpClient { Timeout = TimeSpan.FromSeconds(5) })
                using (HttpResponseMessage answer = await client.GetAsync(serverUrl + "/health")) return answer.IsSuccessStatusCode ? "정상" : "응답 " + (int)answer.StatusCode;
            }
            catch (Exception error)
            {
                for (Exception inner = error; inner != null; inner = inner.InnerException)
                {
                    if (inner is AuthenticationException) return "인증서를 믿을 수 없음";
                }
                return "연결 안 됨 (" + error.GetType().Name + ")";
            }
        }
    }
}
