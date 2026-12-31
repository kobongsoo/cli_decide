//----------------------------------------------------------------------
// 화면(office_bridge.js)이 보낸 메시지 → 문서 읽기 · 쓰기 (MD-049)
// - 화면이 시킬 수 있는 일은 여기 있는 4가지뿐. 우리 서버의 화면이 아니면 답하지 않음
// - 문서는 IDocumentAccess 로만 만져서 Word 없이 시험할 수 있음 (MoaiWordAddin.Tests)
//----------------------------------------------------------------------
using System;
using System.Collections;
using System.Collections.Generic;
using System.Linq;
using System.Web.Script.Serialization;

namespace MoaiWordAddin
{
    public interface IDocumentAccess
    {
        string FileName { get; }
        string ReadBody();
        Dictionary<string, string> ReadProperties();                                  // 'Moai' 로 시작하는 것만
        void WriteProperties(IList<string> remove, IDictionary<string, string> add);  // 쓰지 못하면 예외
    }

    public sealed class WordBridge
    {
        public const int Version = 1;                    // office_bridge.js 의 BRIDGE_VERSION 과 같아야 함
        public const string Prefix = "Moai";
        public const int MaxValueChars = 255;            // Word 문서 속성 글 한 칸의 한도 (서버가 이보다 짧게 나눠 줌)
        public const int MaxNameChars = 100;
        public const int MaxProperties = 50;

        private readonly IDocumentAccess document;
        private readonly string serverOrigin;            // 'https://서버:포트'

        public WordBridge(IDocumentAccess document, string serverOrigin)
        {
            this.document = document;
            this.serverOrigin = serverOrigin;
        }

        //------------------------------------------------------------------
        // 메시지 하나 처리
        // -in : source = 메시지를 보낸 화면의 주소, text = '{"id":1,"type":"readBody"}'
        // -out: 돌려보낼 글 '{"id":1,"ok":true,"value":{…}}' | null = 답하지 않음 (다른 화면 · 모양이 틀린 메시지)
        //------------------------------------------------------------------
        public string Handle(string source, string text)
        {
            if (!ClientSettings.IsSameOrigin(source, serverOrigin)) return null;
            var json = new JavaScriptSerializer { MaxJsonLength = 100 * 1024 * 1024 };   // 긴 본문도 한 번에 (자르기는 화면이 함)
            int id;
            Dictionary<string, object> message;
            try
            {
                message = json.Deserialize<Dictionary<string, object>>(text);
                id = (int)message["id"];
            }
            catch (Exception) { return null; }
            try
            {
                return json.Serialize(new { id, ok = true, value = Run(message) });
            }
            catch (Exception error)
            {
                AddinLog.Remember("문서", error);
                string code = error is BridgeException ? error.Message : "word_error";
                return json.Serialize(new { id, ok = false, error = code });
            }
        }

        private object Run(Dictionary<string, object> message)
        {
            message.TryGetValue("type", out object type);
            switch (type as string)
            {
                case "hello": return new { bridge_version = Version };
                case "readBody": return new { text = document.ReadBody(), file_name = document.FileName };
                case "readProperties": return document.ReadProperties();
                case "writeProperties":
                    CheckChange(message, out List<string> remove, out Dictionary<string, string> add);
                    document.WriteProperties(remove, add);
                    return new { };
                default: throw new BridgeException("unknown_message");
            }
        }

        // 바꾸려는 속성 검사 : 'Moai' 로 시작 · 255자 · 50개까지. 하나라도 어기면 아무것도 쓰지 않음
        private static void CheckChange(Dictionary<string, object> message, out List<string> remove, out Dictionary<string, string> add)
        {
            message.TryGetValue("remove", out object removeValue);
            message.TryGetValue("add", out object addValue);
            if (!(removeValue is ArrayList removeList) || !(addValue is Dictionary<string, object> addMap)) throw new BridgeException("bad_message");
            bool isText = removeList.Cast<object>().All(item => item is string) && addMap.Values.All(item => item is string);
            if (!isText || removeList.Count > MaxProperties || addMap.Count > MaxProperties) throw new BridgeException("bad_message");
            remove = removeList.Cast<string>().ToList();
            add = addMap.ToDictionary(pair => pair.Key, pair => (string)pair.Value);
            bool isOurs = remove.Concat(add.Keys).All(name => name.StartsWith(Prefix, StringComparison.Ordinal) && name.Length <= MaxNameChars);
            if (!isOurs) throw new BridgeException("not_moai_property");
            if (add.Values.Any(value => value.Length > MaxValueChars)) throw new BridgeException("value_too_long");
        }
    }

    // 화면에 그대로 알려도 되는 오류 (짧은 코드만)
    public sealed class BridgeException : Exception
    {
        public BridgeException(string code) : base(code) { }
    }
}
