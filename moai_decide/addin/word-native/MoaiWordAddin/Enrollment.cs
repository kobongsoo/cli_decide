//----------------------------------------------------------------------
// 이 PC 등록 (MD-049 가 MD-048 서버의 /addin/enroll 을 씀)
// - 출입증이 있으면 아직 쓸 수 있는지 묻고, 없거나 끝났으면 설치할 때 받은 등록 코드로 새로 받음
// - 서버가 자동 등록을 안 쓰면(404) 아무것도 하지 않음 → 화면이 지금처럼 접속 키를 물음
//----------------------------------------------------------------------
using System;
using System.Collections.Generic;
using System.Net;
using System.Net.Http;
using System.Text;
using System.Threading.Tasks;
using System.Web.Script.Serialization;

namespace MoaiWordAddin
{
    public sealed class Enrollment
    {
        public const string DeviceHeader = "X-Moai-Device";
        private readonly ClientSettings settings;
        private readonly TokenStore tokens;

        public Enrollment(ClientSettings settings, TokenStore tokens)
        {
            this.settings = settings;
            this.tokens = tokens;
        }

        // -out: 화면 요청에 붙일 출입증 ('' = 없음). 서버에 닿지 못하면 가진 것을 그대로 (안내는 화면 열기에서 함)
        public async Task<string> GetTokenAsync()
        {
            string token = tokens.Load();
            try
            {
                using (var client = new HttpClient { BaseAddress = new Uri(settings.ServerUrl), Timeout = TimeSpan.FromSeconds(10) })
                {
                    client.DefaultRequestHeaders.Add("X-Moai-Addin", "1");
                    if (token != "")
                    {
                        var ask = new HttpRequestMessage(HttpMethod.Get, "/addin/session");
                        ask.Headers.Add(DeviceHeader, token);
                        using (HttpResponseMessage answer = await client.SendAsync(ask).ConfigureAwait(true))
                        {
                            if (answer.StatusCode != HttpStatusCode.Unauthorized) return token;   // 승인 대기 · 막힘 안내는 화면이 함
                        }
                        tokens.Delete();
                    }
                    return settings.EnrollCode == "" ? "" : await EnrollAsync(client).ConfigureAwait(true);
                }
            }
            catch (Exception error) when (error is HttpRequestException || error is TaskCanceledException)
            {
                AddinLog.Remember("등록", error);
                return token;
            }
        }

        private async Task<string> EnrollAsync(HttpClient client)
        {
            var json = new JavaScriptSerializer();
            string pcName = Environment.MachineName + "\\" + Environment.UserName;            // 관리자가 목록에서 알아보게
            string body = json.Serialize(new { code = settings.EnrollCode, pc_name = pcName });
            using (HttpResponseMessage answer = await client.PostAsync("/addin/enroll", new StringContent(body, Encoding.UTF8, "application/json")).ConfigureAwait(true))
            {
                if (!answer.IsSuccessStatusCode) return "";
                var device = json.Deserialize<Dictionary<string, object>>(await answer.Content.ReadAsStringAsync().ConfigureAwait(true));
                string token = (string)device["token"];
                tokens.Save(token);
                return token;
            }
        }
    }
}
