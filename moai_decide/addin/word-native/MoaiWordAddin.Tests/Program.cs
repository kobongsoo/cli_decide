//----------------------------------------------------------------------
// MD-049 메시지 검사 · 설정 · 출입증 보관 시험 (Word · 서버 없이)
//----------------------------------------------------------------------
using System;
using System.Collections;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text;
using System.Web.Script.Serialization;

namespace MoaiWordAddin.Tests
{
    internal static class Program
    {
        private const string Server = "https://decide.local:9100";
        private const string Page = Server + "/addin/word/native.html";
        private static int failedCount;

        private static void Check(string name, bool isOk)
        {
            Console.WriteLine((isOk ? "ok    " : "FAIL  ") + name);
            if (!isOk) failedCount++;
        }

        private sealed class FakeAccess : IDocumentAccess
        {
            internal readonly Dictionary<string, string> Properties = new Dictionary<string, string> { { "MoaiGrade", "S" } };
            internal int WriteCount;
            internal string Text = "본문\r글";
            internal bool IsReadOnly;
            public string FileName { get { return "보고서.docx"; } }
            public string ReadBody() { return Text; }
            public Dictionary<string, string> ReadProperties() { return Properties; }
            public void WriteProperties(IList<string> remove, IDictionary<string, string> add)
            {
                if (IsReadOnly) throw new BridgeException("read_only");
                WriteCount++;
                foreach (string name in remove) Properties.Remove(name);
                foreach (KeyValuePair<string, string> pair in add) Properties[pair.Key] = pair.Value;
            }
        }

        private static Dictionary<string, object> Ask(WordBridge bridge, object message)
        {
            string reply = bridge.Handle(Page, new JavaScriptSerializer().Serialize(message));
            return new JavaScriptSerializer { MaxJsonLength = int.MaxValue }.Deserialize<Dictionary<string, object>>(reply);
        }

        private static object Write(string[] remove, Dictionary<string, object> add) { return new { id = 7, type = "writeProperties", remove, add }; }

        private static void TestBridge()
        {
            var access = new FakeAccess();
            var bridge = new WordBridge(access, Server);
            Check("판 번호", (int)((Dictionary<string, object>)Ask(bridge, new { id = 1, type = "hello" })["value"])["bridge_version"] == 1);
            var body = (Dictionary<string, object>)Ask(bridge, new { id = 2, type = "readBody" })["value"];
            Check("본문과 이름", (string)body["text"] == "본문\r글" && (string)body["file_name"] == "보고서.docx");
            access.Text = new string('가', 3000000);
            Check("긴 본문 300만 자", ((string)((Dictionary<string, object>)Ask(bridge, new { id = 3, type = "readBody" })["value"])["text"]).Length == 3000000);

            // 다른 화면 · 틀린 메시지에는 답하지 않음
            string hello = "{\"id\":1,\"type\":\"hello\"}";
            foreach (string source in new[] { "https://evil.example/addin/word/native.html", "https://decide.local/", "http://decide.local:9100/", "https://decide.local:9100.evil.example/", "about:blank", "" })
                Check("다른 출처 거부 " + source, bridge.Handle(source, hello) == null);
            foreach (string text in new[] { "", "[]", "null", "{", "{\"type\":\"hello\"}", "{\"id\":\"x\"}" }) Check("틀린 모양 무시 " + text, bridge.Handle(Page, text) == null);
            Check("모르는 메시지 거부", (string)Ask(bridge, new { id = 4, type = "deleteFile" })["error"] == "unknown_message");

            // 속성 쓰기
            var good = new Dictionary<string, object> { { "MoaiGrade", "O" }, { "MoaiLabelJson_2", new string('a', 255) } };
            Check("쓰기", (bool)Ask(bridge, Write(new[] { "MoaiGrade" }, good))["ok"] && access.Properties["MoaiGrade"] == "O" && access.WriteCount == 1);
            var refused = new Dictionary<string, object>
            {
                { "다른 속성 쓰기", Write(new string[0], new Dictionary<string, object> { { "Author", "x" } }) },
                { "섞인 속성 쓰기", Write(new string[0], new Dictionary<string, object> { { "MoaiGrade", "C" }, { "MSIP_Label", "x" } }) },
                { "다른 속성 지우기", Write(new[] { "MSIP_Label" }, new Dictionary<string, object>()) },
                { "소문자 이름", Write(new[] { "moaiGrade" }, new Dictionary<string, object>()) },
                { "256자", Write(new string[0], new Dictionary<string, object> { { "MoaiGrade", new string('a', 256) } }) },
                { "글이 아닌 값", Write(new string[0], new Dictionary<string, object> { { "MoaiGrade", 1 } }) },
                { "51개", Write(new string[0], Enumerable.Range(0, 51).ToDictionary(i => "Moai" + i, i => (object)"x")) },
                { "remove 없음", new { id = 7, type = "writeProperties", add = new Dictionary<string, object>() } },
            };
            foreach (KeyValuePair<string, object> item in refused) Check("거부 " + item.Key, !(bool)Ask(bridge, item.Value)["ok"]);
            Check("거부하면 하나도 쓰지 않음", access.WriteCount == 1 && access.Properties["MoaiGrade"] == "O");
            access.IsReadOnly = true;
            Check("읽기 전용", (string)Ask(bridge, Write(new string[0], good))["error"] == "read_only");
        }

        private static ClientSettings Load(string policy, string install, string code = "")
        {
            return ClientSettings.Load((key, name) => name == "EnrollCode" ? code : (key.Contains("Policies") ? policy : install));
        }

        private static void TestSettings()
        {
            foreach (var pair in new Dictionary<string, string> {
                { "https://decide.local:9100", "https://decide.local:9100" }, { " https://decide.local:9100/ ", "https://decide.local:9100" }, { "http://localhost:9148", "http://localhost:9148" },
                { "http://decide.local:9100", "" }, { "https://decide.local/path", "" }, { "https://a@decide.local", "" }, { "file:///c:/x", "" }, { "https://decide.local?x=1", "" }, { "", "" }, { "decide.local", "" } })
                Check("주소 '" + pair.Key + "'", ClientSettings.CleanServerUrl(pair.Key) == pair.Value);
            Check("정책이 먼저", Load("https://policy", "https://install").ServerUrl == "https://policy" && Load("https://policy", "").ServerUrlSource == "그룹 정책");
            Check("설치 값", Load("", "https://install", " code ").ServerUrl == "https://install" && Load("", "https://install", " code ").EnrollCode == "code");
            Check("정책이 틀리면 설치 값으로 넘어가지 않음", Load("http://policy", "https://install").ServerUrl == "");
            Check("없음", Load("", "").ServerUrl == "" && Load("", "").ServerUrlSource == "없음");
        }

        private static void TestToken()
        {
            string folder = Path.Combine(Path.GetTempPath(), "moai_" + Guid.NewGuid().ToString("N"));
            string token = Guid.NewGuid().ToString("N");
            var store = new TokenStore(folder, Server);
            Check("없으면 빈 글", store.Load() == "");
            store.Save(token);
            Check("출입증 왕복", store.Load() == token);
            Check("파일에 그대로 없음", !Encoding.UTF8.GetString(File.ReadAllBytes(Path.Combine(folder, "device.bin"))).Contains(token));
            Check("다른 서버 주소로는 못 풂", new TokenStore(folder, "https://other").Load() == "");
            File.WriteAllText(Path.Combine(folder, "device.bin"), "깨짐");
            Check("깨진 파일", store.Load() == "");
            store.Delete();
            Check("지우기", store.Load() == "");
            Directory.Delete(folder, true);
        }

        private static int Main()
        {
            Console.OutputEncoding = Encoding.UTF8;
            TestBridge();
            TestSettings();
            TestToken();
            Console.WriteLine(failedCount == 0 ? "ALL_OK" : "FAILED " + failedCount);
            return failedCount == 0 ? 0 : 1;
        }
    }
}
