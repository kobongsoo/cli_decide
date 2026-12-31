//----------------------------------------------------------------------
// 진짜 Word 문서 읽기 · 쓰기 (MD-049)
// - 작업창이 붙은 그 창의 문서만 봄 (다른 문서를 앞으로 가져와도 바뀌지 않게)
//----------------------------------------------------------------------
using System;
using System.Collections;
using System.Collections.Generic;

namespace MoaiWordAddin
{
    internal sealed class WordDocumentAccess : IDocumentAccess
    {
        private const int TextProperty = 4;              // msoPropertyTypeString
        private readonly object window;                  // Word.Window

        internal WordDocumentAccess(object window) { this.window = window; }

        private object Document { get { return Late.Get(window, "Document"); } }

        public string FileName { get { return Late.Text(Document, "Name"); } }

        // 본문만 (머리글 · 각주 · 메모는 다른 영역이라 들어가지 않음. 웹 애드인의 body.text 와 같은 범위)
        public string ReadBody() { return Late.Text(Late.Get(Document, "Content"), "Text"); }

        private static List<object> MoaiItems(object document)
        {
            var found = new List<object>();
            foreach (object item in (IEnumerable)Late.Get(document, "CustomDocumentProperties"))
            {
                if (Late.Text(item, "Name").StartsWith(WordBridge.Prefix, StringComparison.Ordinal)) found.Add(item);
            }
            return found;
        }

        public Dictionary<string, string> ReadProperties()
        {
            var properties = new Dictionary<string, string>();
            foreach (object item in MoaiItems(Document)) properties[Late.Text(item, "Name")] = Late.Text(item, "Value");
            return properties;
        }

        public void WriteProperties(IList<string> remove, IDictionary<string, string> add)
        {
            object document = Document;
            bool isLocked = Convert.ToBoolean(Late.Get(document, "ReadOnly")) || Convert.ToBoolean(Late.Get(document, "Final"));
            if (isLocked) throw new BridgeException("read_only");
            foreach (object item in MoaiItems(document))
            {
                if (remove.Contains(Late.Text(item, "Name"))) Late.Call(item, "Delete");
            }
            object properties = Late.Get(document, "CustomDocumentProperties");
            foreach (KeyValuePair<string, string> pair in add) Late.Call(properties, "Add", pair.Key, false, TextProperty, pair.Value);
            Late.Set(document, "Saved", false);          // 속성만 바꾸면 Word 가 '저장할 것이 없다'고 볼 수 있음
        }
    }
}
