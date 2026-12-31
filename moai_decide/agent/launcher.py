#----------------------------------------------------------------------
# moai_agent.exe 의 시작 파일 (MD-040) — PyInstaller 는 묶음 안의 __main__.py 를 바로 못 씀
#----------------------------------------------------------------------

import sys

from agent.moai_agent.__main__ import main

if __name__ == "__main__":
    sys.exit(main())
