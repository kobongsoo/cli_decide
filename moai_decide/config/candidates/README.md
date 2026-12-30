# 후보 정책 파일을 두는 곳

`cso_policy.yaml` 을 바꾸기 전에 영향을 미리 볼 때 씁니다 (MD-045).

1. `config/cso_policy.yaml` 을 이 폴더에 다른 이름으로 복사합니다. 예: `cso_policy_2027.yaml`
2. 복사한 파일을 고칩니다.
3. `POST /reclassify/simulate` 에 파일 이름만 적어 보냅니다. 예: `{"candidate_policy": "cso_policy_2027.yaml"}`

이 폴더의 파일은 운영 판정과 정책 지문에 쓰이지 않습니다. 파일 이름은 `.yaml` 이나 `.yml` 로 끝나야 합니다.
시뮬레이션이 도는 동안 파일을 고치면 그 시뮬레이션은 `stale` 로 끝납니다.
