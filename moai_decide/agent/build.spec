#----------------------------------------------------------------------
# moai_agent.exe 만들기 (MD-040, 윈도우에서)
# - 설치 : pip install pyinstaller
# - 실행 : cd moai_decide && pyinstaller agent/build.spec --distpath agent/dist --workpath agent/build
# - 만든 파이썬과 같은 종류의 exe 가 나옴 : 일반 PC 용은 64비트(x64) 파이썬으로 빌드할 것
#----------------------------------------------------------------------
import os

root = os.path.dirname(SPECPATH)

analysis = Analysis([os.path.join(SPECPATH, "launcher.py")], pathex=[root],
                    excludes=["yaml", "tkinter", "unittest", "pydoc", "numpy", "PIL"])       # 설치본은 설정을 레지스트리에서 읽어 yaml 이 필요 없음
# console=False : 한 시간마다 돌 때 검은 창이 뜨지 않게
exe = EXE(PYZ(analysis.pure), analysis.scripts, analysis.binaries, analysis.datas, name="moai_agent", console=False, upx=False)
