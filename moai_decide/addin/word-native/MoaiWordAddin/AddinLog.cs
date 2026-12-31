//----------------------------------------------------------------------
// 마지막 오류를 메모리에만 기억 (MD-049) — [진단 정보] 에 보임. 파일에는 아무것도 쓰지 않음
// => 오류 글에는 본문 · 주소가 섞일 수 있어 종류(예외 이름)와 어디서 났는지만 남긴다
//----------------------------------------------------------------------
using System;

namespace MoaiWordAddin
{
    internal static class AddinLog
    {
        internal static string LastError { get; private set; } = "없음";

        internal static void Remember(string place, Exception error)
        {
            LastError = $"{DateTime.Now:MM-dd HH:mm} {place} {error.GetType().Name} 0x{error.HResult:X8}";
        }

        // Office 가 부르는 모든 입구를 감쌈 : 어떤 오류도 Word 로 나가지 않게
        internal static void Guard(string place, Action work)
        {
            try { work(); }
            catch (Exception error) { Remember(place, error); }
        }
    }
}
