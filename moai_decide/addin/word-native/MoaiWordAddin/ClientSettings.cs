//----------------------------------------------------------------------
// PC 의 설정과 출입증 (MD-049)
// - 서버 주소 : 그룹 정책(HKLM\Software\Policies\MoAI\WordAddin) → 설치할 때 값(HKLM\Software\MoAI\WordAddin). 둘 다 직원이 바꿀 수 없음
// - 출입증 : %LOCALAPPDATA%\MoAI\WordAddin\device.bin (DPAPI — 이 윈도우 사용자만 풀 수 있음)
//----------------------------------------------------------------------
using System;
using System.IO;
using System.Security.Cryptography;
using System.Text;
using Microsoft.Win32;

namespace MoaiWordAddin
{
    public sealed class ClientSettings
    {
        private const string PolicyKey = @"Software\Policies\MoAI\WordAddin";
        private const string InstallKey = @"Software\MoAI\WordAddin";

        public string ServerUrl { get; private set; }        // 'https://서버:포트' (쓸 수 없는 주소면 '')
        public string ServerUrlSource { get; private set; }  // '그룹 정책' | '설치 값' | '없음'
        public string EnrollCode { get; private set; }       // 없으면 ''

        // -option: read = 레지스트리 읽기 (시험에서 바꿔 끼움)
        public static ClientSettings Load(Func<string, string, string> read = null)
        {
            read = read ?? ReadMachineValue;
            var settings = new ClientSettings { EnrollCode = read(InstallKey, "EnrollCode").Trim() };
            string policyUrl = read(PolicyKey, "ServerUrl");
            string url = policyUrl != "" ? policyUrl : read(InstallKey, "ServerUrl");
            settings.ServerUrl = CleanServerUrl(url);
            settings.ServerUrlSource = policyUrl != "" ? "그룹 정책" : (url != "" ? "설치 값" : "없음");
            return settings;
        }

        // 32비트 Word 도 64비트 자리의 같은 값을 읽음
        private static string ReadMachineValue(string keyName, string valueName)
        {
            RegistryView view = Environment.Is64BitOperatingSystem ? RegistryView.Registry64 : RegistryView.Registry32;
            using (RegistryKey machine = RegistryKey.OpenBaseKey(RegistryHive.LocalMachine, view))
            using (RegistryKey key = machine.OpenSubKey(keyName))
            {
                return key?.GetValue(valueName) as string ?? "";
            }
        }

        //------------------------------------------------------------------
        // 서버 주소 다듬기 : https 만 (시험용으로 같은 컴퓨터의 http://localhost 만 예외). 틀리면 ''
        //------------------------------------------------------------------
        public static string CleanServerUrl(string text)
        {
            if (!Uri.TryCreate((text ?? "").Trim(), UriKind.Absolute, out Uri url)) return "";
            bool isLocal = url.Host == "localhost" || url.Host == "127.0.0.1";
            bool isAllowed = url.Scheme == Uri.UriSchemeHttps || (url.Scheme == Uri.UriSchemeHttp && isLocal);
            bool isPlain = url.UserInfo == "" && url.PathAndQuery == "/" && url.Fragment == "";
            return isAllowed && isPlain ? url.GetLeftPart(UriPartial.Authority) : "";
        }

        public static bool IsSameOrigin(string address, string serverOrigin)
        {
            return serverOrigin != "" && Uri.TryCreate(address, UriKind.Absolute, out Uri url) && url.GetLeftPart(UriPartial.Authority) == serverOrigin;
        }

        // 작업창 자료를 두는 폴더 (사용자별)
        public static string UserFolder
        {
            get { return Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "MoAI", "WordAddin"); }
        }
    }

    //------------------------------------------------------------------
    // 출입증 보관 : 서버 주소를 섞어 암호화 → 주소가 바뀌면 옛 출입증은 풀리지 않아 새로 등록함
    //------------------------------------------------------------------
    public sealed class TokenStore
    {
        private readonly string path;
        private readonly byte[] entropy;

        public TokenStore(string folder, string serverUrl)
        {
            path = Path.Combine(folder, "device.bin");
            entropy = Encoding.UTF8.GetBytes("MoAI.WordAddin|" + serverUrl);
        }

        public void Save(string token)
        {
            Directory.CreateDirectory(Path.GetDirectoryName(path));
            File.WriteAllBytes(path, ProtectedData.Protect(Encoding.UTF8.GetBytes(token), entropy, DataProtectionScope.CurrentUser));
        }

        // -out: 출입증 | '' = 없거나 풀 수 없음
        public string Load()
        {
            try { return Encoding.UTF8.GetString(ProtectedData.Unprotect(File.ReadAllBytes(path), entropy, DataProtectionScope.CurrentUser)); }
            catch (Exception error) when (error is IOException || error is UnauthorizedAccessException || error is CryptographicException) { return ""; }
        }

        public void Delete() { File.Delete(path); }
    }
}
