#----------------------------------------------------------------------
# 구간 판정 공용 함수 — 구간마다 나온 판정에서 '결정 구간' 을 고른다 (음성 · 동영상 · 긴 문서가 함께 씀)
# - 설치 : 없음 (표준 라이브러리만)
# - 실행 : from src.classifier.chunk_common import pick_deciding_chunk
# - 출처 : MD-017 audio_classifier.py 에 있던 함수를 MD-026 에서 옮김 (동작 같음)
#----------------------------------------------------------------------
# 호출 예시
# results = [{"code":"O","label":"open","probs":{"open":0.99}}, {"code":"S","label":"secure","probs":{"secure":0.8}}]
# pick_deciding_chunk(results)   # => 1 (등급이 더 높은 구간)
#----------------------------------------------------------------------

from src.server.triage import GRADE_RANK


#------------------------------------------------------------------
# 결정 구간을 고른다. => 등급이 가장 높은 구간, 같으면 그 등급 확률이 큰 구간, 그래도 같으면 앞 구간
# -in : chunk_results:list = [{'code','label','probs',...}, ...]
# -out: deciding_index:int = 결정 구간 번호 (0부터)
#------------------------------------------------------------------
def pick_deciding_chunk(chunk_results:list) -> int:
    assert chunk_results, f'chunk_results is empty'

    deciding_index = 0
    for index in range(1, len(chunk_results)):
        candidate = chunk_results[index]
        best = chunk_results[deciding_index]
        candidate_rank = GRADE_RANK.get(candidate["code"], -1)
        best_rank = GRADE_RANK.get(best["code"], -1)

        #-------------------------------------------------------------------
        if candidate_rank > best_rank:
            deciding_index = index
        #-------------------------------------------------------------------
        elif candidate_rank == best_rank:
            candidate_prob = float(candidate["probs"].get(candidate["label"], 0.0))
            best_prob = float(best["probs"].get(best["label"], 0.0))
            if candidate_prob > best_prob:
                deciding_index = index
    return deciding_index
