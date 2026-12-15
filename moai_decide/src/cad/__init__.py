#----------------------------------------------------------------------
# src.cad 패키지 — CAD 파일(DXF · DWG · STEP · IGES · STL) 분류 블록
# - cad_extractor  : 서버(3.9)에서 CAD 워커를 띄워 글 · 그림을 받아 옴
# - cad_classifier : 받은 글은 LLM, 그림은 VLM 으로 판정해 C/S/O 를 고름
# - cad_worker     : CAD 전용 가상환경(.venv_cad, 3.12)에서 실행 — 여기서 import 하지 않음
#                    (ezdxf · trimesh · OCP 가 서버 파이썬에 없어서 import 하면 오류)
#----------------------------------------------------------------------
from .cad_extractor import *
from .cad_classifier import *
