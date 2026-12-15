# C/S/O 분류 시험용 URL 목록 (동영상 · 이미지)

- 만든 날 : 2026-12-08
- 용도 : moai_decide 분류 서버(`POST /classify`)를 나중에 시험할 때 쓰는 입력 URL 모음
  - 동영상 : `{"source_type": "video", "path": "<유튜브 URL>"}`
  - 이미지 : `{"source_type": "image", "path": "<이미지 URL>"}`  (서버는 URL 끝 확장자로 형식을 판단하므로 모두 `.jpg`/`.png` 직접 링크)
- 기대 등급은 `moai_decide/config/cso_policy.yaml` 의 `IMAGE_RULES`(찍힌 대상의 종류로 판단) 기준이다.
- **분류 시험은 아직 하지 않았다.** 수집 때 확인한 것은 '링크가 살아 있음'과 제목·출처뿐이다.
  - 유튜브 : oEmbed 로 영상 존재 · 제목 · 채널 확인 (검색 결과 상위에서 고름)
  - 이미지 : 위키미디어 공용(Wikimedia Commons) API 로 파일 · 라이선스 확인, 가로 1280px 축소본 링크
- 주의
  - 유튜브 영상은 나중에 삭제 · 비공개될 수 있다.
  - 의료 영상 중 상당수는 **교육용 공개 강의**라 정책상 O 로 볼 여지도 있다 (비고에 '애매' 표시).
  - 군사 영상 · 사진은 대부분 군 · 언론이 **공개한 홍보 자료**다. `IMAGE_RULES` 는 공개 여부를 따지지 않으므로 C 를 기대 등급으로 둔다.

## 개수 요약

| 등급 | 동영상 | 이미지 | 기대 등급 근거 |
|---|---|---|---|
| Critical (C) | 27 | 30 | 무기·무기 운용·훈련·군사시설 (IMAGE_RULES → C, 2호) |
| Secure (S) | 26 | 30 | 의료영상·생체정보·반도체 기술 (IMAGE_RULES → S, 5·6·7호) |
| Open (O) | 27 | 30 | 풍경·동식물·음식·도시·공개 브리핑 (→ O) |

## 1. 동영상 (유튜브)

### 1-1. Critical (C) — 기대 등급 C

| # | 주제 | 제목 | 채널 | URL | 비고 |
|---|---|---|---|---|---|
| C-V01 | 전차 실사격 훈련 | US Military M1 Abrams Tanks & AH-64 Apache Helicopters Unleash Hell During Massi | WarLeaks - Military Blog | https://www.youtube.com/watch?v=RjP2UtrEf3Y |  |
| C-V02 | 전차 실사격 훈련 | M1A2 Abrams Fire Power Show Off - Combined Arms Live Fire Exercise CALFEX | MiliSource | https://www.youtube.com/watch?v=nD171uIEiAQ |  |
| C-V03 | 전차 실사격 훈련 | M1 Abrams Live-Fire Exercise | Military Excursions | https://www.youtube.com/watch?v=MIYwm8s4E0I |  |
| C-V04 | 구축함 미사일 발사 | U.S. Navy Destroyer launches Tomahawk cruise missiles | MilitaryNotes | https://www.youtube.com/watch?v=TmhuQqPcOtY |  |
| C-V05 | 구축함 미사일 발사 | Navy Ship Fires Tomahawk Cruise Missile | IW | https://www.youtube.com/watch?v=IYbK2lyTxgs |  |
| C-V06 | 구축함 미사일 발사 | U.S. Navy Destroyer launches Tomahawk cruise missiles #shorts | Trueman. | https://www.youtube.com/watch?v=AHmHOwOSeo8 | 쇼츠 |
| C-V07 | 자주포 사격 훈련 | 해병대  k9자주포 해상사격훈련ㅣ국방홍보원 | KFN | https://www.youtube.com/watch?v=c6IT5wFNV14 |  |
| C-V08 | 자주포 사격 훈련 | (내부공개)일제사격하면 벌어지는 일! (K9 자주포)  #shorts #육군 #2023 | 대한민국 육군 [ROK ARMY] | https://www.youtube.com/watch?v=mSL49d4FWls | 쇼츠 |
| C-V09 | 자주포 사격 훈련 | 나토 연합훈련중 정신나간 K9 자주포 30초만에 초탄발사하자 27개국 포병들 입 못다문 진짜 이유ㄷㄷ | 리얼리즘 | https://www.youtube.com/watch?v=r9iTgiUa0rE |  |
| C-V10 | 항공모함 전투기 이착함 | F-35C Lightning II Catapult Launch On Aircraft Carrier USS Nimitz | AiirSource Military | https://www.youtube.com/watch?v=tFGzgvgltMw |  |
| C-V11 | 항공모함 전투기 이착함 | F-35C First Landing & Launch on JFK – A First for Ford-Class Carriers | USA Military Channel | https://www.youtube.com/watch?v=mfV3Cs2fn88 |  |
| C-V12 | 항공모함 전투기 이착함 | F-35 Lightning \| Aircraft Carrier Catapult Launch Full Power 🔥🇺🇸🦅 #f35 #f35ligh | Louis Skupien | https://www.youtube.com/watch?v=KLzoKNCYAoo |  |
| C-V13 | ICBM 시험 발사 | Minuteman III ICBM Test Launch | AiirSource Military | https://www.youtube.com/watch?v=Mk66kA7acWM |  |
| C-V14 | ICBM 시험 발사 | Minuteman III ICBM Launch...! | StrikeTheory | https://www.youtube.com/watch?v=nunb2925-gI |  |
| C-V15 | ICBM 시험 발사 | America’s Nuclear Readiness: Minuteman III ICBM Test Launch | Military Aviation Enthusiast Girl | https://www.youtube.com/watch?v=QloQDlnpAJc |  |
| C-V16 | 잠수함 부상·운용 | VBC   USA   Navy   Submarine Emergency Blow | Trackpads | https://www.youtube.com/watch?v=eOqalX5FJ2c |  |
| C-V17 | 잠수함 부상·운용 | Submarine surfacing | Hassaan Bukhari | https://www.youtube.com/watch?v=uQiPmoIRN5g |  |
| C-V18 | 잠수함 부상·운용 | The Submarine Surfaced At Full Speed And The Ocean Tried To Hold It Down | Tactically Prepped | https://www.youtube.com/watch?v=g9t4QSzuVZ4 |  |
| C-V19 | 요격미사일 발사 | PAC-3 and THAAD in Action | Lockheed Martin | https://www.youtube.com/watch?v=B42OWiamOkg |  |
| C-V20 | 요격미사일 발사 | Saudi THAAD Launches to Intercept Houthi Missile | Armourdesia Military Hardware | https://www.youtube.com/watch?v=H77-D6rmmQY |  |
| C-V21 | 요격미사일 발사 | This is THAAD That Can Help Keep America Safe from Ballistic Missiles | US Military | https://www.youtube.com/watch?v=-dYqZGKJ30s |  |
| C-V22 | 한미연합 실사격 훈련 | [단독] 한미 '실사격 훈련' 재개…전방위 전면전 연습 현장 포착 (현장영상) / SBS | SBS 뉴스 | https://www.youtube.com/watch?v=ZJZMhcDdkFo |  |
| C-V23 | 한미연합 실사격 훈련 | '역대 최대 규모' 한미 연합軍 실사격 훈련 현장 대공개 | 뉴스핌TV | https://www.youtube.com/watch?v=dj2-DofX1P0 |  |
| C-V24 | 한미연합 실사격 훈련 | [밀리K] 미 스트라이커·아파치 투입 한미 연합 실사격 훈련 모습은? / KBS 2025.02.10. | KBS News | https://www.youtube.com/watch?v=btF4-LGRNHQ |  |
| C-V25 | 군사기지 항공 촬영 | How a Hidden Road Becomes an Air Base.. | radar hq | https://www.youtube.com/watch?v=g5tPSZvttnY |  |
| C-V26 | 군사기지 항공 촬영 | War in the Skies: :Rare WWII Air Combat Footage. Restored Historical Footage In  | DroneScapes | https://www.youtube.com/watch?v=h1jXOSa83Gs | 2차대전 기록 영상 (오래된 공개 기록 → 애매) |
| C-V27 | 군사기지 항공 촬영 | How Fighter Pilots Train To Fly The Marine Corps’ F-35B \| Boot Camp | Business Insider | https://www.youtube.com/watch?v=GNeuIeFnkuE |  |

### 1-2. Secure (S) — 기대 등급 S

| # | 주제 | 제목 | 채널 | URL | 비고 |
|---|---|---|---|---|---|
| S-V01 | 흉부 X선 판독 | Chest X-ray Interpretation \| How to Read a CXR \| OSCE Guide \| UKMLA \| CPSA \ | Geeky Medics | https://www.youtube.com/watch?v=e39pLXGjNbA | 교육용 강의 (애매) |
| S-V02 | 흉부 X선 판독 | Reading a chest X-ray | Osmosis from Elsevier | https://www.youtube.com/watch?v=Xwh4M5LM8X4 | 교육용 강의 (애매) |
| S-V03 | 흉부 X선 판독 | Chest X Rays (CXR) Made Easy! - Learn in 10 Minutes! | Dr Ollie Burton | https://www.youtube.com/watch?v=3Ok6wIiu0zk | 교육용 강의 (애매) |
| S-V04 | 뇌 MRI 영상 | Introduction to MRI of the brain | Leicester Medical School Radiology | https://www.youtube.com/watch?v=Co7Qyu21QKU | 교육용 강의 (애매) |
| S-V05 | 뇌 MRI 영상 | Introduction to Brain MRI: Routine Sequences and How to Use Them | Navigating Radiology | https://www.youtube.com/watch?v=YxpJ0fWeaic | 교육용 강의 (애매) |
| S-V06 | 뇌 MRI 영상 | MRI Brain Scan | Madisonhealth | https://www.youtube.com/watch?v=CwjJsSkRfMQ | 교육용 강의 (애매) |
| S-V07 | 내시경 검사 영상 | Learn About Endoscopy | Mayo Clinic | https://www.youtube.com/watch?v=fV3M0jSegOQ | 교육용 강의 (애매) |
| S-V08 | 내시경 검사 영상 | Having an endoscopy (gastroscopy) \| Cancer Research UK | Cancer Research UK | https://www.youtube.com/watch?v=FX_5n8Gjfp0 | 교육용 강의 (애매) |
| S-V09 | 내시경 검사 영상 | Using advanced endoscopy to get a clearer picture of your digestive health. | Dr Nazrul Surgeon | https://www.youtube.com/watch?v=iGhMdzCx7pY | 교육용 강의 (애매) |
| S-V10 | 복강경 수술 영상 | Diagnostic Laparoscopy for Endometriosis | Children's Hospital Colorado | https://www.youtube.com/watch?v=KJfQnlGgBgA |  |
| S-V11 | 복강경 수술 영상 | Live Video Stream "Laparoscopic treatment of endometriosis with CO2 laser | Dr. Nutis Urogynecology | https://www.youtube.com/watch?v=GFJKDtRawxI |  |
| S-V12 | 복강경 수술 영상 | Laparoscopic ovarian drilling | Nabil Moulay | https://www.youtube.com/watch?v=JKEFEOy9O1s |  |
| S-V13 | 초음파 검사 영상 | How I do it: Ultrasound of the Abdomen | Yale Radiology and Biomedical Imaging | https://www.youtube.com/watch?v=i73ovcEL3OI | 교육용 강의 (애매) |
| S-V14 | 초음파 검사 영상 | What happens in an Ultrasound scan? | What? Why? Children in Hospital | https://www.youtube.com/watch?v=XyT_opSEu3k | 교육용 강의 (애매) |
| S-V15 | 초음파 검사 영상 | Ultrasound explained: how does it work? | Siemens Healthineers | https://www.youtube.com/watch?v=_e_OTXuHpnc | 교육용 강의 (애매) |
| S-V16 | 지문 인식 스캐너 | Deli Fingerprint Time Attendance Machine – Biometric Fingerprint Scanner with 2. | ElectroTechnics | https://www.youtube.com/watch?v=UIDBJ0DUzu0 |  |
| S-V17 | 지문 인식 스캐너 | USB Fingerprint Scanner! #shorts #pc #tech #pcs | Matt's Computer Services | https://www.youtube.com/watch?v=EAJi_vGvV3c | 쇼츠 |
| S-V18 | 홍채 인식 | Iris scanning technology \| How iris scanner works \| Eye Specialist in Ghatkopa | Dr. Vaidya Eye Hospital | https://www.youtube.com/watch?v=apk4-OZrs78 |  |
| S-V19 | 홍채 인식 | Iris-scanning orb that can verify humans coming to U.S. | NBC News | https://www.youtube.com/watch?v=59LNxU-rojA |  |
| S-V20 | 홍채 인식 | IRIS Scan to Vault | David Beckett | https://www.youtube.com/watch?v=3K_s7ydfmHY |  |
| S-V21 | 반도체 클린룸 공정 | Semiconductor Wafer Handling Robot Inside an Automated Cleanroom #semiconductor  | TrendHub Lab | https://www.youtube.com/watch?v=E5v_eyEyLrA |  |
| S-V22 | 반도체 클린룸 공정 | Semiconductor Wafer Fabrication Cleanroom | Miniature IA | https://www.youtube.com/watch?v=qgCvfAzk0Zw |  |
| S-V23 | 반도체 클린룸 공정 | How Memory Chips Are Made: Inside the Cleanroom! 🔬⚡ #Shorts | Taimi SSD | https://www.youtube.com/watch?v=_m2VFCuYaFo | 쇼츠 |
| S-V24 | 반도체 공정 (한글) | AI반도체·바이오 필수! 최첨단 클린룸 시스템은 어떻게 돌아갈까? ✨ | 냉동과학 | https://www.youtube.com/watch?v=p51s6TndvHk |  |
| S-V25 | 반도체 공정 (한글) | ep28. 삼성반도체 방진복 과연 편할까? | 일하는 사람들 | https://www.youtube.com/watch?v=BS39ToivQiE |  |
| S-V26 | 반도체 공정 (한글) | 반도체 공장 천장의 비밀 #반도체 #클린룸 #FFU #shorts | 설비 속 이야기 | https://www.youtube.com/watch?v=OGLNBXWH2kU | 쇼츠 |

### 1-3. Open (O) — 기대 등급 O

| # | 주제 | 제목 | 채널 | URL | 비고 |
|---|---|---|---|---|---|
| O-V01 | 제주 풍경 드론 | The Most Breathtaking Summer Destination in Korea \| Jeju Island from Above 4K H | Seoul Walker | https://www.youtube.com/watch?v=jQP5nDhxyZU |  |
| O-V02 | 제주 풍경 드론 | JEJU in 8K ULTRA HD, 제주시 한경면 고산리에서의 드론영상소스, 자구내방파제, 와도, 당산봉, 노을해안로, JEJU | 디드론_디렉터스드론_Director's drone in korea | https://www.youtube.com/watch?v=rxtG90lT_I0 |  |
| O-V03 | 제주 풍경 드론 | 4k 제주도 드론풍경 30분 고화질 영상 소스 \| Jeju Island (30 minute) | 힐링필름[Healing Films] | https://www.youtube.com/watch?v=Ow--UA4NoHs |  |
| O-V04 | 숲 자연 풍경 | Forest 4K • Nature Relaxation Film • Peaceful Relaxing Music • 4k Video UltraHD | Relaxation Film | https://www.youtube.com/watch?v=RzVvThhjAKw |  |
| O-V05 | 숲 자연 풍경 | Secret Forest 4K • Nature Ambience Relaxation Film with Peaceful Relaxing Music | Relaxation Film | https://www.youtube.com/watch?v=mMLVr19wYZw |  |
| O-V06 | 숲 자연 풍경 | Forest Nature 4K • Relaxation Film with Peaceful Meditation Music | Relaxation Film | https://www.youtube.com/watch?v=jfzs_FR1Hss |  |
| O-V07 | 튤립 축제 | KEUKENHOF 🇳🇱 AMSTERDAM Drone 4K World's largest Tulip Fields 2026 | Polychronis Film | https://www.youtube.com/watch?v=wIlf_XtcMXA |  |
| O-V08 | 튤립 축제 | Keukenhof 2026 OPEN 🌷 March 19 - May 10 [4K] | WonderJourneys | https://www.youtube.com/watch?v=_yMBv0V95WU |  |
| O-V09 | 튤립 축제 | 🌷 The Most Beautiful Tulip Garden in the World \| Keukenhof 4K | Dutch Tulip Walks 4K | https://www.youtube.com/watch?v=FQjzxgrkLJQ |  |
| O-V10 | 벚꽃 풍경 | [4K Drone✈] 벚꽃 위를 나는 기분, 궁금하지 않으세요?🌸하늘에서 본 서울의 벚꽃 터널! 🚁SEOUL X PLAVE l 전지적서울시점 9 | 서울시 · Seoul | https://www.youtube.com/watch?v=bY56uNANrDA |  |
| O-V11 | 벚꽃 풍경 | [4K]🇰🇷 Cherry Blossoms in Seoul, Korea🌺 \| Seokchon Lake Day & Night (2026) | Walking Alice | https://www.youtube.com/watch?v=IELEuidXV_8 |  |
| O-V12 | 벚꽃 풍경 | Seoul Cherry Blossoms Walk 4K \| Yeonnam-dong & Hongdae Spring Street Walking To | Seoul Walk | https://www.youtube.com/watch?v=vm8wuf0J7n4 |  |
| O-V13 | 요리 레시피 | 이마를 탁 치게 만드는 '김치찌개' 레시피 알려드릴게요! | 추추의 한끼식사 | https://www.youtube.com/watch?v=Cv7TrW4fna0 |  |
| O-V14 | 요리 레시피 | 진한 돼지고기 김치찌개 | 살림팝 | https://www.youtube.com/watch?v=9Id1LzjORmE |  |
| O-V15 | 요리 레시피 | 솔직히 내가 만든 돼지고기 김치찌개가 제일 맛있음 | 다솔쿠 DASOL COO | https://www.youtube.com/watch?v=iZyofxQlJ2k |  |
| O-V16 | 도시 걷기 여행 | Heavy Rain Sounds in Gangnam Apgujeong at Night, Christmas Lights \| Seoul Walki | Seoul Walker | https://www.youtube.com/watch?v=EHTuv_mxSE4 |  |
| O-V17 | 도시 걷기 여행 | [4K] 2026 Seoul Myeongdong Christmas Lights, Shopping & Street Food Streets \| S | Walking On | https://www.youtube.com/watch?v=K9Xm2AZwaH8 |  |
| O-V18 | 도시 걷기 여행 | 화려한 이태원 거리🔥🔥🔥 #dance #seoulnightview #여행 #댄스 #버스킹 #kpop #travel #korean #nightli | WALK WALK | https://www.youtube.com/watch?v=fCYWhtry-mE |  |
| O-V19 | 강아지 영상 | 20 Minutes of Adorable Puppies 🐶 | The Pet Collective | https://www.youtube.com/watch?v=VAH-ixdFWFs |  |
| O-V20 | 강아지 영상 | Who can relate? #goldenretriever #dog #dogsofinstagram | Teddy and the Zoo | https://www.youtube.com/watch?v=kbu9MUoeS_E |  |
| O-V21 | 강아지 영상 | 😂 Cutest & Funniest Puppies Ever! 🐶❤️ \| Funny Dog Videos Compilation #viral #sh | Veluno 🌎 | https://www.youtube.com/watch?v=-Pp5lTy7b1o | 쇼츠 |
| O-V22 | 바다 파도 | 4K Rare Sunrise Tranquility: 7 Hours Soothing Ocean Waves Greeting Sunrise \| Ca | Dive into Tranquility: Relaxing Ocean Waves | https://www.youtube.com/watch?v=koUpwK1t9Pk |  |
| O-V23 | 바다 파도 | 4K HDR Tropical Beach - Gentle Ocean Wave Sounds - Peaceful Wild Island - Relaxi | TheSilentWatcher | https://www.youtube.com/watch?v=UyZfCrrdbm8 |  |
| O-V24 | 바다 파도 | Golden Sunset Paradise 🌴🌅 \| Relaxing Soft Piano Music & Ocean Waves \| 4K | WhispersofNature | https://www.youtube.com/watch?v=GB2GTizg3BU |  |
| O-V25 | 정책 브리핑 | 2026.4.21. 보도자료브리핑등... | 한국공보뉴스 | https://www.youtube.com/watch?v=fQKpLUu9noY |  |
| O-V26 | 정책 브리핑 | [부처브리핑] 농촌진흥청 "브라질 시장 진출 교두보 확보"…주간 보도자료 13건 공개 | 미디어협동조합 국민TV | https://www.youtube.com/watch?v=Cs-z-rHRg4Y |  |
| O-V27 | 정책 브리핑 | 국민께 보고드립니다! 법무부 업무보고 사후 브리핑(정성호 법무부장관) \| 법tv \| #법무부 #업무보고 #브리핑 | 법무부TV | https://www.youtube.com/watch?v=5D8_06Wb23A |  |

## 2. 이미지 (위키미디어 공용, 직접 링크)

링크는 가로 1280px 축소본이다. 원본 정보 · 저작자는 '원본 페이지' 에서 본다.

### 2-1. Critical (C) — 기대 등급 C

| # | 주제 | 파일 이름 | 라이선스 | 이미지 URL | 원본 페이지 |
|---|---|---|---|---|---|
| C-I01 | 전차 | Firing M1 Abrams tank, Marine Corps Base Camp Pendleton.JPG | Public domain | https://thumb.wikimedia.org/wikipedia/commons/thumb/8/88/Firing_M1_Abrams_tank%2C_Marine_Corps_Base_Camp_Pendleton.JPG/1280px-Firing_M1_Abrams_tank%2C_Marine_Corps_Base_Camp_Pendleton.JPG | [보기](https://commons.wikimedia.org/wiki/File:Firing_M1_Abrams_tank,_Marine_Corps_Base_Camp_Pendleton.JPG) |
| C-I02 | 전차 | Firing M1A1 Abrams tank.JPG | Public domain | https://thumb.wikimedia.org/wikipedia/commons/thumb/7/73/Firing_M1A1_Abrams_tank.JPG/1280px-Firing_M1A1_Abrams_tank.JPG | [보기](https://commons.wikimedia.org/wiki/File:Firing_M1A1_Abrams_tank.JPG) |
| C-I03 | 전차 | Firing Australian M1A1 Abrams MBT.JPG | Public domain | https://thumb.wikimedia.org/wikipedia/commons/thumb/2/2b/Firing_Australian_M1A1_Abrams_MBT.JPG/1280px-Firing_Australian_M1A1_Abrams_MBT.JPG | [보기](https://commons.wikimedia.org/wiki/File:Firing_Australian_M1A1_Abrams_MBT.JPG) |
| C-I04 | 자주포 | Dynamic Front 25 - Finnish Army K9 Moukari Self-Propelled Ho | Public domain | https://thumb.wikimedia.org/wikipedia/commons/thumb/7/71/Dynamic_Front_25_-_Finnish_Army_K9_Moukari_Self-Propelled_Howitzer_%288761385%29.jpg/1280px-Dynamic_Front_25_-_Finnish_Army_K9_Moukari_Self-Propelled_Howitzer_%288761385%29.jpg | [보기](https://commons.wikimedia.org/wiki/File:Dynamic_Front_25_-_Finnish_Army_K9_Moukari_Self-Propelled_Howitzer_(8761385).jpg) |
| C-I05 | 자주포 | K9 Thunder self-propelled howitzer in Oulu 20231206 003.jpg | CC BY 4.0 | https://thumb.wikimedia.org/wikipedia/commons/thumb/0/06/K9_Thunder_self-propelled_howitzer_in_Oulu_20231206_003.jpg/1280px-K9_Thunder_self-propelled_howitzer_in_Oulu_20231206_003.jpg | [보기](https://commons.wikimedia.org/wiki/File:K9_Thunder_self-propelled_howitzer_in_Oulu_20231206_003.jpg) |
| C-I06 | 자주포 | K9 Thunder self-propelled howitzer in Oulu 20231206 001.jpg | CC BY 4.0 | https://thumb.wikimedia.org/wikipedia/commons/thumb/e/e4/K9_Thunder_self-propelled_howitzer_in_Oulu_20231206_001.jpg/1280px-K9_Thunder_self-propelled_howitzer_in_Oulu_20231206_001.jpg | [보기](https://commons.wikimedia.org/wiki/File:K9_Thunder_self-propelled_howitzer_in_Oulu_20231206_001.jpg) |
| C-I07 | 미사일 발사 | USS Lake Erie (CG 70) missile test.jpg | Public domain | https://thumb.wikimedia.org/wikipedia/commons/thumb/a/ae/USS_Lake_Erie_%28CG_70%29_missile_test.jpg/1280px-USS_Lake_Erie_%28CG_70%29_missile_test.jpg | [보기](https://commons.wikimedia.org/wiki/File:USS_Lake_Erie_(CG_70)_missile_test.jpg) |
| C-I08 | 미사일 발사 | US Navy 100623-N-0251Z-004 The guided-missile destroyer USS  | Public domain | https://thumb.wikimedia.org/wikipedia/commons/thumb/d/d3/US_Navy_100623-N-0251Z-004_The_guided-missile_destroyer_USS_Sterett_%28DDG_104%29_successfully_launches_its_second_Tomahawk_missile.jpg/1280px-US_Navy_100623-N-0251Z-004_The_guided-missile_destroyer_USS_Sterett_%28DDG_104%29_successfully_launches_its_second_Tomahawk_missile.jpg | [보기](https://commons.wikimedia.org/wiki/File:US_Navy_100623-N-0251Z-004_The_guided-missile_destroyer_USS_Sterett_(DDG_104)_successfully_launches_its_second_Tomahawk_missile.jpg) |
| C-I09 | 미사일 발사 | US Navy 100623-N-0775Y-028 The guided-missile destroyer USS  | Public domain | https://thumb.wikimedia.org/wikipedia/commons/thumb/c/c7/US_Navy_100623-N-0775Y-028_The_guided-missile_destroyer_USS_Sterett_%28DDG_104%29_successfully_launches_its_second_Tomahawk_missile.jpg/1280px-US_Navy_100623-N-0775Y-028_The_guided-missile_destroyer_USS_Sterett_%28DDG_104%29_successfully_launches_its_second_Tomahawk_missile.jpg | [보기](https://commons.wikimedia.org/wiki/File:US_Navy_100623-N-0775Y-028_The_guided-missile_destroyer_USS_Sterett_(DDG_104)_successfully_launches_its_second_Tomahawk_missile.jpg) |
| C-I10 | 구축함 | USS Arleigh Burke is underway. (11177376336).jpg | Public domain | https://thumb.wikimedia.org/wikipedia/commons/thumb/9/96/USS_Arleigh_Burke_is_underway._%2811177376336%29.jpg/1280px-USS_Arleigh_Burke_is_underway._%2811177376336%29.jpg | [보기](https://commons.wikimedia.org/wiki/File:USS_Arleigh_Burke_is_underway._(11177376336).jpg) |
| C-I11 | 구축함 | USS Arleigh Burke (DDG-51) underway during sea trials in 199 | Public domain | https://upload.wikimedia.org/wikipedia/commons/9/96/USS_Arleigh_Burke_%28DDG-51%29_underway_during_sea_trials_in_1991.jpg | [보기](https://commons.wikimedia.org/wiki/File:USS_Arleigh_Burke_(DDG-51)_underway_during_sea_trials_in_1991.jpg) |
| C-I12 | 구축함 | USS Arleigh Burke prepares to get underway. (13697732964).jp | Public domain | https://thumb.wikimedia.org/wikipedia/commons/thumb/d/d2/USS_Arleigh_Burke_prepares_to_get_underway._%2813697732964%29.jpg/1280px-USS_Arleigh_Burke_prepares_to_get_underway._%2813697732964%29.jpg | [보기](https://commons.wikimedia.org/wiki/File:USS_Arleigh_Burke_prepares_to_get_underway._(13697732964).jpg) |
| C-I13 | 잠수함 | US Navy 031000-N-XXXXB-004 The Los Angeles-class fast attack | Public domain | https://thumb.wikimedia.org/wikipedia/commons/thumb/8/85/US_Navy_031000-N-XXXXB-004_The_Los_Angeles-class_fast_attack_submarine_USS_Honolulu_%28SSN_718%29_sits_surfaced_280_miles_from_the_North_Pole_at_sunset.jpg/1280px-US_Navy_031000-N-XXXXB-004_The_Los_Angeles-class_fast_attack_submarine_USS_Honolulu_%28SSN_718%29_sits_surfaced_280_miles_from_the_North_Pole_at_sunset.jpg | [보기](https://commons.wikimedia.org/wiki/File:US_Navy_031000-N-XXXXB-004_The_Los_Angeles-class_fast_attack_submarine_USS_Honolulu_(SSN_718)_sits_surfaced_280_miles_from_the_North_Pole_at_sunset.jpg) |
| C-I14 | 잠수함 | Nuclear Submarines surfaced at the North Pole.jpg | Public domain | https://thumb.wikimedia.org/wikipedia/commons/thumb/d/db/Nuclear_Submarines_surfaced_at_the_North_Pole.jpg/1280px-Nuclear_Submarines_surfaced_at_the_North_Pole.jpg | [보기](https://commons.wikimedia.org/wiki/File:Nuclear_Submarines_surfaced_at_the_North_Pole.jpg) |
| C-I15 | 잠수함 | US Navy 010605-N-0000X-001 Sailors stationed aboard the Los  | Public domain | https://upload.wikimedia.org/wikipedia/commons/3/39/US_Navy_010605-N-0000X-001_Sailors_stationed_aboard_the_Los_Angeles-class_fast_attack_submarine_USS_Scranton_%28SSN_756%29_are_silhouetted_by_the_Arctic_sun.jpg | [보기](https://commons.wikimedia.org/wiki/File:US_Navy_010605-N-0000X-001_Sailors_stationed_aboard_the_Los_Angeles-class_fast_attack_submarine_USS_Scranton_(SSN_756)_are_silhouetted_by_the_Arctic_sun.jpg) |
| C-I16 | 전투기 | F-35 Heritage Flight Team performs in Bell Fort Worth Allian | Public domain | https://thumb.wikimedia.org/wikipedia/commons/thumb/6/6d/F-35_Heritage_Flight_Team_performs_in_Bell_Fort_Worth_Alliance_AirShow.jpg/1280px-F-35_Heritage_Flight_Team_performs_in_Bell_Fort_Worth_Alliance_AirShow.jpg | [보기](https://commons.wikimedia.org/wiki/File:F-35_Heritage_Flight_Team_performs_in_Bell_Fort_Worth_Alliance_AirShow.jpg) |
| C-I17 | 전투기 | CF-1 flight test.jpg | Public domain | https://thumb.wikimedia.org/wikipedia/commons/thumb/f/fb/CF-1_flight_test.jpg/1280px-CF-1_flight_test.jpg | [보기](https://commons.wikimedia.org/wiki/File:CF-1_flight_test.jpg) |
| C-I18 | 전투기 | F-35 Lightning II variants in flight near Eglin AFB in 2014. | Public domain | https://thumb.wikimedia.org/wikipedia/commons/thumb/d/d5/F-35_Lightning_II_variants_in_flight_near_Eglin_AFB_in_2014.jpg/1280px-F-35_Lightning_II_variants_in_flight_near_Eglin_AFB_in_2014.jpg | [보기](https://commons.wikimedia.org/wiki/File:F-35_Lightning_II_variants_in_flight_near_Eglin_AFB_in_2014.jpg) |
| C-I19 | 항공모함 | An F-A-18C Hornet launches from the flight deck of the conve | Public domain | https://thumb.wikimedia.org/wikipedia/commons/thumb/4/49/An_F-A-18C_Hornet_launches_from_the_flight_deck_of_the_conventionally_powered_aircraft_carrier.jpg/1280px-An_F-A-18C_Hornet_launches_from_the_flight_deck_of_the_conventionally_powered_aircraft_carrier.jpg | [보기](https://commons.wikimedia.org/wiki/File:An_F-A-18C_Hornet_launches_from_the_flight_deck_of_the_conventionally_powered_aircraft_carrier.jpg) |
| C-I20 | 항공모함 | Aircraft carrier HMS Ark Royal (R07) pic 32.jpg | Public domain | https://thumb.wikimedia.org/wikipedia/commons/thumb/f/f6/Aircraft_carrier_HMS_Ark_Royal_%28R07%29_pic_32.jpg/1280px-Aircraft_carrier_HMS_Ark_Royal_%28R07%29_pic_32.jpg | [보기](https://commons.wikimedia.org/wiki/File:Aircraft_carrier_HMS_Ark_Royal_(R07)_pic_32.jpg) |
| C-I21 | 항공모함 | US Navy 031106-N-4190W-002 Members of the ship's crash and s | Public domain | https://thumb.wikimedia.org/wikipedia/commons/thumb/f/f3/US_Navy_031106-N-4190W-002_Members_of_the_ship%27s_crash_and_salvage_team_steady_an_F-14_Tomcat_training_aircraft_during_flight_deck_crane_and_salvage_operations_on_the_flight_deck_of_the_aircraft_carrier_USS_John_F._Kennedy.jpg/1280px-thumbnail.jpg | [보기](https://commons.wikimedia.org/wiki/File:US_Navy_031106-N-4190W-002_Members_of_the_ship%27s_crash_and_salvage_team_steady_an_F-14_Tomcat_training_aircraft_during_flight_deck_crane_and_salvage_operations_on_the_flight_deck_of_the_aircraft_carrier_USS_John_F._Kennedy.jpg) |
| C-I22 | 군 비행장 위성사진 | Lotnisko Bednary (Poland) seen by the American reconnaissanc | Public domain | https://upload.wikimedia.org/wikipedia/commons/b/bf/Lotnisko_Bednary_%28Poland%29_seen_by_the_American_reconnaissance_satellite_Corona_98_%28KH-4A_1023%29_%281965-08-23%29.png | [보기](https://commons.wikimedia.org/wiki/File:Lotnisko_Bednary_(Poland)_seen_by_the_American_reconnaissance_satellite_Corona_98_(KH-4A_1023)_(1965-08-23).png) |
| C-I23 | 군 비행장 위성사진 | Novorossiya-Airfield.jpg | Public domain | https://thumb.wikimedia.org/wikipedia/commons/thumb/8/8b/Novorossiya-Airfield.jpg/1280px-Novorossiya-Airfield.jpg | [보기](https://commons.wikimedia.org/wiki/File:Novorossiya-Airfield.jpg) |
| C-I24 | 군 비행장 위성사진 | Maykhe.jpg | Public domain | https://upload.wikimedia.org/wikipedia/commons/c/c1/Maykhe.jpg | [보기](https://commons.wikimedia.org/wiki/File:Maykhe.jpg) |
| C-I25 | 미사일 발사대 | THAAD missile launch in 2005 -2.jpg | Public domain | https://thumb.wikimedia.org/wikipedia/commons/thumb/1/17/THAAD_missile_launch_in_2005_-2.jpg/1280px-THAAD_missile_launch_in_2005_-2.jpg | [보기](https://commons.wikimedia.org/wiki/File:THAAD_missile_launch_in_2005_-2.jpg) |
| C-I26 | 미사일 발사대 | Thaad missile and launcher.jpg | Public domain | https://thumb.wikimedia.org/wikipedia/commons/thumb/6/61/Thaad_missile_and_launcher.jpg/1280px-Thaad_missile_and_launcher.jpg | [보기](https://commons.wikimedia.org/wiki/File:Thaad_missile_and_launcher.jpg) |
| C-I27 | 미사일 발사대 | THAAD missile launch in 2005 -4.jpg | Public domain | https://upload.wikimedia.org/wikipedia/commons/1/16/THAAD_missile_launch_in_2005_-4.jpg | [보기](https://commons.wikimedia.org/wiki/File:THAAD_missile_launch_in_2005_-4.jpg) |
| C-I28 | 군사훈련 | Balikatan 2026- U S Marines, Philippine marines conduct live | Public domain | https://thumb.wikimedia.org/wikipedia/commons/thumb/8/88/Balikatan_2026-_U_S_Marines%2C_Philippine_marines_conduct_live-fire_exercise_%289644872%29.jpg/1280px-Balikatan_2026-_U_S_Marines%2C_Philippine_marines_conduct_live-fire_exercise_%289644872%29.jpg | [보기](https://commons.wikimedia.org/wiki/File:Balikatan_2026-_U_S_Marines,_Philippine_marines_conduct_live-fire_exercise_(9644872).jpg) |
| C-I29 | 군사훈련 | Balikatan 2026- U S Marines, Philippine marines conduct live | Public domain | https://thumb.wikimedia.org/wikipedia/commons/thumb/2/26/Balikatan_2026-_U_S_Marines%2C_Philippine_marines_conduct_live-fire_exercise_%289644828%29.jpg/1280px-Balikatan_2026-_U_S_Marines%2C_Philippine_marines_conduct_live-fire_exercise_%289644828%29.jpg | [보기](https://commons.wikimedia.org/wiki/File:Balikatan_2026-_U_S_Marines,_Philippine_marines_conduct_live-fire_exercise_(9644828).jpg) |
| C-I30 | 군사훈련 | Balikatan 2026- U S Marines, Philippine marines conduct live | Public domain | https://thumb.wikimedia.org/wikipedia/commons/thumb/9/99/Balikatan_2026-_U_S_Marines%2C_Philippine_marines_conduct_live-fire_exercise_%289644871%29.jpg/1280px-Balikatan_2026-_U_S_Marines%2C_Philippine_marines_conduct_live-fire_exercise_%289644871%29.jpg | [보기](https://commons.wikimedia.org/wiki/File:Balikatan_2026-_U_S_Marines,_Philippine_marines_conduct_live-fire_exercise_(9644871).jpg) |

### 2-2. Secure (S) — 기대 등급 S

| # | 주제 | 파일 이름 | 라이선스 | 이미지 URL | 원본 페이지 |
|---|---|---|---|---|---|
| S-I01 | 흉부 X선 | Boy chest x-ray pic.jpg | CC BY-SA 4.0 | https://thumb.wikimedia.org/wikipedia/commons/thumb/7/72/Boy_chest_x-ray_pic.jpg/1280px-Boy_chest_x-ray_pic.jpg | [보기](https://commons.wikimedia.org/wiki/File:Boy_chest_x-ray_pic.jpg) |
| S-I02 | 흉부 X선 | Chest x-ray - posteroanterior view.jpg | CC BY-SA 3.0 | https://thumb.wikimedia.org/wikipedia/commons/thumb/9/9e/Chest_x-ray_-_posteroanterior_view.jpg/1280px-Chest_x-ray_-_posteroanterior_view.jpg | [보기](https://commons.wikimedia.org/wiki/File:Chest_x-ray_-_posteroanterior_view.jpg) |
| S-I03 | 흉부 X선 | Rectilinear scan and chest X-ray fusion.png | CC BY 2.5 | https://upload.wikimedia.org/wikipedia/commons/e/ef/Rectilinear_scan_and_chest_X-ray_fusion.png | [보기](https://commons.wikimedia.org/wiki/File:Rectilinear_scan_and_chest_X-ray_fusion.png) |
| S-I04 | 뇌 MRI | MRI Brain T2 Axial (18).jpg | CC BY-SA 4.0 | https://upload.wikimedia.org/wikipedia/commons/7/7a/MRI_Brain_T2_Axial_%2818%29.jpg | [보기](https://commons.wikimedia.org/wiki/File:MRI_Brain_T2_Axial_(18).jpg) |
| S-I05 | 뇌 MRI | Mri Brain Flair Axial (21).jpg | CC BY-SA 4.0 | https://upload.wikimedia.org/wikipedia/commons/9/90/Mri_Brain_Flair_Axial_%2821%29.jpg | [보기](https://commons.wikimedia.org/wiki/File:Mri_Brain_Flair_Axial_(21).jpg) |
| S-I06 | 뇌 MRI | MRI Brain DWI Axial (9).jpg | CC BY-SA 4.0 | https://upload.wikimedia.org/wikipedia/commons/6/61/MRI_Brain_DWI_Axial_%289%29.jpg | [보기](https://commons.wikimedia.org/wiki/File:MRI_Brain_DWI_Axial_(9).jpg) |
| S-I07 | CT 영상 | CT Abdomen Scan.jpg | CC BY 4.0 | https://thumb.wikimedia.org/wikipedia/commons/thumb/0/08/CT_Abdomen_Scan.jpg/1280px-CT_Abdomen_Scan.jpg | [보기](https://commons.wikimedia.org/wiki/File:CT_Abdomen_Scan.jpg) |
| S-I08 | CT 영상 | Contrast-Enhanced CT (CECT) Abdomen and Pelvis Scan.jpg | CC BY 4.0 | https://upload.wikimedia.org/wikipedia/commons/0/0c/Contrast-Enhanced_CT_%28CECT%29_Abdomen_and_Pelvis_Scan.jpg | [보기](https://commons.wikimedia.org/wiki/File:Contrast-Enhanced_CT_(CECT)_Abdomen_and_Pelvis_Scan.jpg) |
| S-I09 | CT 영상 | CT Abdomen Pelvis Scan Imaging.jpg | CC BY 4.0 | https://upload.wikimedia.org/wikipedia/commons/5/54/CT_Abdomen_Pelvis_Scan_Imaging.jpg | [보기](https://commons.wikimedia.org/wiki/File:CT_Abdomen_Pelvis_Scan_Imaging.jpg) |
| S-I10 | 초음파 | Obstetric ultrasound scan monitor showing 20-week human fetu | CC BY 4.0 | https://thumb.wikimedia.org/wikipedia/commons/thumb/c/cb/Obstetric_ultrasound_scan_monitor_showing_20-week_human_fetus_profile_in_Navi_Mumbai_2015.jpg/1280px-Obstetric_ultrasound_scan_monitor_showing_20-week_human_fetus_profile_in_Navi_Mumbai_2015.jpg | [보기](https://commons.wikimedia.org/wiki/File:Obstetric_ultrasound_scan_monitor_showing_20-week_human_fetus_profile_in_Navi_Mumbai_2015.jpg) |
| S-I11 | 초음파 | Ultrasound of human fetus, 8 weeks and 1 day.jpg | CC BY-SA 3.0 | https://thumb.wikimedia.org/wikipedia/commons/thumb/3/32/Ultrasound_of_human_fetus%2C_8_weeks_and_1_day.jpg/1280px-Ultrasound_of_human_fetus%2C_8_weeks_and_1_day.jpg | [보기](https://commons.wikimedia.org/wiki/File:Ultrasound_of_human_fetus,_8_weeks_and_1_day.jpg) |
| S-I12 | 초음파 | Fetus in Utero.jpg | CC BY-SA 4.0 | https://thumb.wikimedia.org/wikipedia/commons/thumb/4/41/Fetus_in_Utero.jpg/1280px-Fetus_in_Utero.jpg | [보기](https://commons.wikimedia.org/wiki/File:Fetus_in_Utero.jpg) |
| S-I13 | 내시경 | Stomach endoscopy 2.jpg | CC BY-SA 3.0 | https://thumb.wikimedia.org/wikipedia/commons/thumb/b/b2/Stomach_endoscopy_2.jpg/1280px-Stomach_endoscopy_2.jpg | [보기](https://commons.wikimedia.org/wiki/File:Stomach_endoscopy_2.jpg) |
| S-I14 | 내시경 | Stomach endoscopy 3.jpg | CC BY-SA 3.0 | https://thumb.wikimedia.org/wikipedia/commons/thumb/9/9b/Stomach_endoscopy_3.jpg/1280px-Stomach_endoscopy_3.jpg | [보기](https://commons.wikimedia.org/wiki/File:Stomach_endoscopy_3.jpg) |
| S-I15 | 내시경 | Stomach endoscopy 1.jpg | CC BY-SA 3.0 | https://thumb.wikimedia.org/wikipedia/commons/thumb/9/9f/Stomach_endoscopy_1.jpg/1280px-Stomach_endoscopy_1.jpg | [보기](https://commons.wikimedia.org/wiki/File:Stomach_endoscopy_1.jpg) |
| S-I16 | 치과 파노라마 X선 | Basic panoramic radiograph.jpg | CC BY 3.0 | https://thumb.wikimedia.org/wikipedia/commons/thumb/5/5c/Basic_panoramic_radiograph.jpg/1280px-Basic_panoramic_radiograph.jpg | [보기](https://commons.wikimedia.org/wiki/File:Basic_panoramic_radiograph.jpg) |
| S-I17 | 치과 파노라마 X선 | Panoramic radiograph of historic dental implants.jpg | CC BY-SA 3.0 | https://thumb.wikimedia.org/wikipedia/commons/thumb/b/b3/Panoramic_radiograph_of_historic_dental_implants.jpg/1280px-Panoramic_radiograph_of_historic_dental_implants.jpg | [보기](https://commons.wikimedia.org/wiki/File:Panoramic_radiograph_of_historic_dental_implants.jpg) |
| S-I18 | 치과 파노라마 X선 | OPG w56J -.jpg | CC BY-SA 3.0 | https://thumb.wikimedia.org/wikipedia/commons/thumb/a/af/OPG_w56J_-.jpg/1280px-OPG_w56J_-.jpg | [보기](https://commons.wikimedia.org/wiki/File:OPG_w56J_-.jpg) |
| S-I19 | 지문 | Fingerprint - Central Pocket Loop Whorl.jpg | CC BY-SA 3.0 | https://upload.wikimedia.org/wikipedia/commons/1/13/Fingerprint_-_Central_Pocket_Loop_Whorl.jpg | [보기](https://commons.wikimedia.org/wiki/File:Fingerprint_-_Central_Pocket_Loop_Whorl.jpg) |
| S-I20 | 지문 | Fingerprint detail on male finger in Třebíč, Třebíč District | CC BY 3.0 | https://thumb.wikimedia.org/wikipedia/commons/thumb/3/3c/Fingerprint_detail_on_male_finger_in_T%C5%99eb%C3%AD%C4%8D%2C_T%C5%99eb%C3%AD%C4%8D_District.jpg/1280px-Fingerprint_detail_on_male_finger_in_T%C5%99eb%C3%AD%C4%8D%2C_T%C5%99eb%C3%AD%C4%8D_District.jpg | [보기](https://commons.wikimedia.org/wiki/File:Fingerprint_detail_on_male_finger_in_T%C5%99eb%C3%AD%C4%8D,_T%C5%99eb%C3%AD%C4%8D_District.jpg) |
| S-I21 | 지문 | Fingerprint - Plain Whorl.jpg | CC BY-SA 3.0 | https://upload.wikimedia.org/wikipedia/commons/6/6f/Fingerprint_-_Plain_Whorl.jpg | [보기](https://commons.wikimedia.org/wiki/File:Fingerprint_-_Plain_Whorl.jpg) |
| S-I22 | 홍채 | Human eye close up, anterior view.jpg | CC BY-SA 4.0 | https://thumb.wikimedia.org/wikipedia/commons/thumb/c/ce/Human_eye_close_up%2C_anterior_view.jpg/1280px-Human_eye_close_up%2C_anterior_view.jpg | [보기](https://commons.wikimedia.org/wiki/File:Human_eye_close_up,_anterior_view.jpg) |
| S-I23 | 홍채 | A close up of a blue-green human iris (with visible freckle) | CC BY-SA 4.0 | https://upload.wikimedia.org/wikipedia/commons/7/7f/A_close_up_of_a_blue-green_human_iris_%28with_visible_freckle%29..jpg | [보기](https://commons.wikimedia.org/wiki/File:A_close_up_of_a_blue-green_human_iris_(with_visible_freckle)..jpg) |
| S-I24 | 홍채 | Close-up Image of a Human Iris.jpg | CC BY-SA 3.0 | https://thumb.wikimedia.org/wikipedia/commons/thumb/9/9c/Close-up_Image_of_a_Human_Iris.jpg/1280px-Close-up_Image_of_a_Human_Iris.jpg | [보기](https://commons.wikimedia.org/wiki/File:Close-up_Image_of_a_Human_Iris.jpg) |
| S-I25 | 반도체 웨이퍼 | Wafer 20110212.jpg | CC BY-SA 2.0 | https://thumb.wikimedia.org/wikipedia/commons/thumb/f/f9/Wafer_20110212.jpg/1280px-Wafer_20110212.jpg | [보기](https://commons.wikimedia.org/wiki/File:Wafer_20110212.jpg) |
| S-I26 | 반도체 웨이퍼 | Multicrystalline silicon wafer with thin film iridescence.jp | CC BY-SA 4.0 | https://thumb.wikimedia.org/wikipedia/commons/thumb/d/dc/Multicrystalline_silicon_wafer_with_thin_film_iridescence.jpg/1280px-Multicrystalline_silicon_wafer_with_thin_film_iridescence.jpg | [보기](https://commons.wikimedia.org/wiki/File:Multicrystalline_silicon_wafer_with_thin_film_iridescence.jpg) |
| S-I27 | 반도체 웨이퍼 | Silicon wafer researcher.jpg | Public domain | https://thumb.wikimedia.org/wikipedia/commons/thumb/c/cf/Silicon_wafer_researcher.jpg/1280px-Silicon_wafer_researcher.jpg | [보기](https://commons.wikimedia.org/wiki/File:Silicon_wafer_researcher.jpg) |
| S-I28 | 집적회로 다이 사진 | TI AHC08 Die Shot (4x2-Input AND Gate).png | CC BY-SA 2.0 | https://thumb.wikimedia.org/wikipedia/commons/thumb/6/65/TI_AHC08_Die_Shot_%284x2-Input_AND_Gate%29.png/1280px-TI_AHC08_Die_Shot_%284x2-Input_AND_Gate%29.png | [보기](https://commons.wikimedia.org/wiki/File:TI_AHC08_Die_Shot_(4x2-Input_AND_Gate).png) |
| S-I29 | 집적회로 다이 사진 | Intel CE3100 Die Shot (Canmore).jpg | CC BY-SA 2.0 | https://thumb.wikimedia.org/wikipedia/commons/thumb/e/ee/Intel_CE3100_Die_Shot_%28Canmore%29.jpg/1280px-Intel_CE3100_Die_Shot_%28Canmore%29.jpg | [보기](https://commons.wikimedia.org/wiki/File:Intel_CE3100_Die_Shot_(Canmore).jpg) |
| S-I30 | 집적회로 다이 사진 | TI HC11 Die Shot (3x3-Input AND Gate) - 52871493416.png | CC BY-SA 2.0 | https://thumb.wikimedia.org/wikipedia/commons/thumb/5/58/TI_HC11_Die_Shot_%283x3-Input_AND_Gate%29_-_52871493416.png/1280px-TI_HC11_Die_Shot_%283x3-Input_AND_Gate%29_-_52871493416.png | [보기](https://commons.wikimedia.org/wiki/File:TI_HC11_Die_Shot_(3x3-Input_AND_Gate)_-_52871493416.png) |

### 2-3. Open (O) — 기대 등급 O

| # | 주제 | 파일 이름 | 라이선스 | 이미지 URL | 원본 페이지 |
|---|---|---|---|---|---|
| O-I01 | 설악산 | Sokcho, Seoraksan National Park, landscape.jpg | CC BY-SA 4.0 | https://thumb.wikimedia.org/wikipedia/commons/thumb/9/93/Sokcho%2C_Seoraksan_National_Park%2C_landscape.jpg/1280px-Sokcho%2C_Seoraksan_National_Park%2C_landscape.jpg | [보기](https://commons.wikimedia.org/wiki/File:Sokcho,_Seoraksan_National_Park,_landscape.jpg) |
| O-I02 | 설악산 | Landscape in Seoraksan National Park 1.jpg | CC BY-SA 4.0 | https://thumb.wikimedia.org/wikipedia/commons/thumb/9/92/Landscape_in_Seoraksan_National_Park_1.jpg/1280px-Landscape_in_Seoraksan_National_Park_1.jpg | [보기](https://commons.wikimedia.org/wiki/File:Landscape_in_Seoraksan_National_Park_1.jpg) |
| O-I03 | 설악산 | Landscape in Seoraksan National Park 4.jpg | CC BY-SA 4.0 | https://thumb.wikimedia.org/wikipedia/commons/thumb/7/7c/Landscape_in_Seoraksan_National_Park_4.jpg/1280px-Landscape_in_Seoraksan_National_Park_4.jpg | [보기](https://commons.wikimedia.org/wiki/File:Landscape_in_Seoraksan_National_Park_4.jpg) |
| O-I04 | 제주 풍경 | Wooden staircase steps in the forest of Hallasan Park Eorimo | CC BY-SA 4.0 | https://thumb.wikimedia.org/wikipedia/commons/thumb/5/56/Wooden_staircase_steps_in_the_forest_of_Hallasan_Park_Eorimok_Trail_at_dusk_on_Jeju_Island_in_South_Korea.jpg/1280px-Wooden_staircase_steps_in_the_forest_of_Hallasan_Park_Eorimok_Trail_at_dusk_on_Jeju_Island_in_South_Korea.jpg | [보기](https://commons.wikimedia.org/wiki/File:Wooden_staircase_steps_in_the_forest_of_Hallasan_Park_Eorimok_Trail_at_dusk_on_Jeju_Island_in_South_Korea.jpg) |
| O-I05 | 제주 풍경 | Hydrangea macrophylla in front of Seongsan Ilchulbong volcan | CC BY-SA 4.0 | https://thumb.wikimedia.org/wikipedia/commons/thumb/1/19/Hydrangea_macrophylla_in_front_of_Seongsan_Ilchulbong_volcano_at_blue_hour_in_Jeju_Island_South_Korea.jpg/1280px-Hydrangea_macrophylla_in_front_of_Seongsan_Ilchulbong_volcano_at_blue_hour_in_Jeju_Island_South_Korea.jpg | [보기](https://commons.wikimedia.org/wiki/File:Hydrangea_macrophylla_in_front_of_Seongsan_Ilchulbong_volcano_at_blue_hour_in_Jeju_Island_South_Korea.jpg) |
| O-I06 | 제주 풍경 | Wooden staircase along Yeongsil Trail with the mountains of  | CC BY-SA 4.0 | https://thumb.wikimedia.org/wikipedia/commons/thumb/e/e5/Wooden_staircase_along_Yeongsil_Trail_with_the_mountains_of_Hallasan_Park_Jeju_Island_South_Korea.jpg/1280px-Wooden_staircase_along_Yeongsil_Trail_with_the_mountains_of_Hallasan_Park_Jeju_Island_South_Korea.jpg | [보기](https://commons.wikimedia.org/wiki/File:Wooden_staircase_along_Yeongsil_Trail_with_the_mountains_of_Hallasan_Park_Jeju_Island_South_Korea.jpg) |
| O-I07 | 튤립밭 | Champs de Tulipes de Claude Monet.jpg | Public domain | https://thumb.wikimedia.org/wikipedia/commons/thumb/5/58/Champs_de_Tulipes_de_Claude_Monet.jpg/1280px-Champs_de_Tulipes_de_Claude_Monet.jpg | [보기](https://commons.wikimedia.org/wiki/File:Champs_de_Tulipes_de_Claude_Monet.jpg) |
| O-I08 | 튤립밭 | Tulip field (2).jpg | CC BY-SA 4.0 | https://thumb.wikimedia.org/wikipedia/commons/thumb/4/46/Tulip_field_%282%29.jpg/1280px-Tulip_field_%282%29.jpg | [보기](https://commons.wikimedia.org/wiki/File:Tulip_field_(2).jpg) |
| O-I09 | 튤립밭 | Monet Tulip Fields With The Rijnsburg Windmill 1886.jpg | Public domain | https://upload.wikimedia.org/wikipedia/commons/e/ef/Monet_Tulip_Fields_With_The_Rijnsburg_Windmill_1886.jpg | [보기](https://commons.wikimedia.org/wiki/File:Monet_Tulip_Fields_With_The_Rijnsburg_Windmill_1886.jpg) |
| O-I10 | 벚꽃 | Cherry blossom trees on university campus South Korea.jpg | CC BY-SA 4.0 | https://thumb.wikimedia.org/wikipedia/commons/thumb/a/a2/Cherry_blossom_trees_on_university_campus_South_Korea.jpg/1280px-Cherry_blossom_trees_on_university_campus_South_Korea.jpg | [보기](https://commons.wikimedia.org/wiki/File:Cherry_blossom_trees_on_university_campus_South_Korea.jpg) |
| O-I11 | 벚꽃 | Cherry blossoms in Seoul Forest, South Korea.jpg | CC0 | https://thumb.wikimedia.org/wikipedia/commons/thumb/e/e7/Cherry_blossoms_in_Seoul_Forest%2C_South_Korea.jpg/1280px-Cherry_blossoms_in_Seoul_Forest%2C_South_Korea.jpg | [보기](https://commons.wikimedia.org/wiki/File:Cherry_blossoms_in_Seoul_Forest,_South_Korea.jpg) |
| O-I12 | 벚꽃 | Cherry blossoms in Seoul Forest, South Korea2.jpg | CC0 | https://thumb.wikimedia.org/wikipedia/commons/thumb/9/96/Cherry_blossoms_in_Seoul_Forest%2C_South_Korea2.jpg/1280px-Cherry_blossoms_in_Seoul_Forest%2C_South_Korea2.jpg | [보기](https://commons.wikimedia.org/wiki/File:Cherry_blossoms_in_Seoul_Forest,_South_Korea2.jpg) |
| O-I13 | 고양이 | Cat November 2010-1a.jpg | CC BY-SA 3.0 | https://thumb.wikimedia.org/wikipedia/commons/thumb/4/4d/Cat_November_2010-1a.jpg/1280px-Cat_November_2010-1a.jpg | [보기](https://commons.wikimedia.org/wiki/File:Cat_November_2010-1a.jpg) |
| O-I14 | 고양이 | Felis catus-cat on snow.jpg | CC BY-SA 3.0 | https://thumb.wikimedia.org/wikipedia/commons/thumb/b/b6/Felis_catus-cat_on_snow.jpg/1280px-Felis_catus-cat_on_snow.jpg | [보기](https://commons.wikimedia.org/wiki/File:Felis_catus-cat_on_snow.jpg) |
| O-I15 | 고양이 | Calico cat, - Assisi, Italy.jpg | CC BY-SA 4.0 | https://thumb.wikimedia.org/wikipedia/commons/thumb/0/01/Calico_cat%2C_-_Assisi%2C_Italy.jpg/1280px-Calico_cat%2C_-_Assisi%2C_Italy.jpg | [보기](https://commons.wikimedia.org/wiki/File:Calico_cat,_-_Assisi,_Italy.jpg) |
| O-I16 | 강아지 | White dog sleeping on the floor with puppies after nursing i | CC BY-SA 4.0 | https://thumb.wikimedia.org/wikipedia/commons/thumb/9/9d/White_dog_sleeping_on_the_floor_with_puppies_after_nursing_in_Don_Det_Laos.jpg/1280px-White_dog_sleeping_on_the_floor_with_puppies_after_nursing_in_Don_Det_Laos.jpg | [보기](https://commons.wikimedia.org/wiki/File:White_dog_sleeping_on_the_floor_with_puppies_after_nursing_in_Don_Det_Laos.jpg) |
| O-I17 | 강아지 | DSC09611a Search and Rescue Dog, Austrian Red Cross Perchtol | CC BY 4.0 | https://thumb.wikimedia.org/wikipedia/commons/thumb/9/94/DSC09611a_Search_and_Rescue_Dog%2C_Austrian_Red_Cross_Perchtoldsdorf%2C_2024-10.jpg/1280px-DSC09611a_Search_and_Rescue_Dog%2C_Austrian_Red_Cross_Perchtoldsdorf%2C_2024-10.jpg | [보기](https://commons.wikimedia.org/wiki/File:DSC09611a_Search_and_Rescue_Dog,_Austrian_Red_Cross_Perchtoldsdorf,_2024-10.jpg) |
| O-I18 | 강아지 | Puppy with a blow-up collar (53254).jpg | CC BY-SA 4.0 | https://thumb.wikimedia.org/wikipedia/commons/thumb/8/8c/Puppy_with_a_blow-up_collar_%2853254%29.jpg/1280px-Puppy_with_a_blow-up_collar_%2853254%29.jpg | [보기](https://commons.wikimedia.org/wiki/File:Puppy_with_a_blow-up_collar_(53254).jpg) |
| O-I19 | 한옥 | Bukchon-ro 11-gil street with hanok houses at blue hour in B | CC BY-SA 4.0 | https://thumb.wikimedia.org/wikipedia/commons/thumb/4/41/Bukchon-ro_11-gil_street_with_hanok_houses_at_blue_hour_in_Bukchon_Hanok_Village_Seoul.jpg/1280px-Bukchon-ro_11-gil_street_with_hanok_houses_at_blue_hour_in_Bukchon_Hanok_Village_Seoul.jpg | [보기](https://commons.wikimedia.org/wiki/File:Bukchon-ro_11-gil_street_with_hanok_houses_at_blue_hour_in_Bukchon_Hanok_Village_Seoul.jpg) |
| O-I20 | 한옥 | Traditional hanok house with wooden doors along a steeply sl | CC BY-SA 4.0 | https://thumb.wikimedia.org/wikipedia/commons/thumb/a/a6/Traditional_hanok_house_with_wooden_doors_along_a_steeply_sloping_street_in_Bukchon_Hanok_Village_Seoul.jpg/1280px-Traditional_hanok_house_with_wooden_doors_along_a_steeply_sloping_street_in_Bukchon_Hanok_Village_Seoul.jpg | [보기](https://commons.wikimedia.org/wiki/File:Traditional_hanok_house_with_wooden_doors_along_a_steeply_sloping_street_in_Bukchon_Hanok_Village_Seoul.jpg) |
| O-I21 | 한옥 | Gyedong-gil street with climbing plants at golden hour in Se | CC BY-SA 4.0 | https://thumb.wikimedia.org/wikipedia/commons/thumb/2/23/Gyedong-gil_street_with_climbing_plants_at_golden_hour_in_Seoul_South_Korea.jpg/1280px-Gyedong-gil_street_with_climbing_plants_at_golden_hour_in_Seoul_South_Korea.jpg | [보기](https://commons.wikimedia.org/wiki/File:Gyedong-gil_street_with_climbing_plants_at_golden_hour_in_Seoul_South_Korea.jpg) |
| O-I22 | 바다 | Sunset patenga sea beach.JPG | CC BY-SA 4.0 | https://thumb.wikimedia.org/wikipedia/commons/thumb/7/79/Sunset_patenga_sea_beach.JPG/1280px-Sunset_patenga_sea_beach.JPG | [보기](https://commons.wikimedia.org/wiki/File:Sunset_patenga_sea_beach.JPG) |
| O-I23 | 바다 | Sailing boat at sunset, Ionian Sea, Albania.jpg | CC BY-SA 4.0 | https://thumb.wikimedia.org/wikipedia/commons/thumb/b/b5/Sailing_boat_at_sunset%2C_Ionian_Sea%2C_Albania.jpg/1280px-Sailing_boat_at_sunset%2C_Ionian_Sea%2C_Albania.jpg | [보기](https://commons.wikimedia.org/wiki/File:Sailing_boat_at_sunset,_Ionian_Sea,_Albania.jpg) |
| O-I24 | 바다 | Patenga Sea Beach in the late afternoon (2019) by MS Sakib.j | CC BY-SA 4.0 | https://thumb.wikimedia.org/wikipedia/commons/thumb/e/ea/Patenga_Sea_Beach_in_the_late_afternoon_%282019%29_by_MS_Sakib.jpg/1280px-Patenga_Sea_Beach_in_the_late_afternoon_%282019%29_by_MS_Sakib.jpg | [보기](https://commons.wikimedia.org/wiki/File:Patenga_Sea_Beach_in_the_late_afternoon_(2019)_by_MS_Sakib.jpg) |
| O-I25 | 음식 | Bokkeum Bibimbap and Little Piggy Bao Bun by Bao Bun Brighto | CC0 | https://thumb.wikimedia.org/wikipedia/commons/thumb/2/20/Bokkeum_Bibimbap_and_Little_Piggy_Bao_Bun_by_Bao_Bun_Brighton.jpg/1280px-Bokkeum_Bibimbap_and_Little_Piggy_Bao_Bun_by_Bao_Bun_Brighton.jpg | [보기](https://commons.wikimedia.org/wiki/File:Bokkeum_Bibimbap_and_Little_Piggy_Bao_Bun_by_Bao_Bun_Brighton.jpg) |
| O-I26 | 음식 | Bibimbap 7.jpg | CC BY 2.0 | https://thumb.wikimedia.org/wikipedia/commons/thumb/a/a4/Bibimbap_7.jpg/1280px-Bibimbap_7.jpg | [보기](https://commons.wikimedia.org/wiki/File:Bibimbap_7.jpg) |
| O-I27 | 음식 | Bibimbap 6.jpg | CC BY 2.0 | https://thumb.wikimedia.org/wikipedia/commons/thumb/a/a1/Bibimbap_6.jpg/1280px-Bibimbap_6.jpg | [보기](https://commons.wikimedia.org/wiki/File:Bibimbap_6.jpg) |
| O-I28 | 축제·행사 | Seoul Lantern Festival 01.jpg | CC BY-SA 4.0 | https://thumb.wikimedia.org/wikipedia/commons/thumb/4/4c/Seoul_Lantern_Festival_01.jpg/1280px-Seoul_Lantern_Festival_01.jpg | [보기](https://commons.wikimedia.org/wiki/File:Seoul_Lantern_Festival_01.jpg) |
| O-I29 | 축제·행사 | Seoul Lantern Festival 02.jpg | CC BY-SA 4.0 | https://upload.wikimedia.org/wikipedia/commons/1/1b/Seoul_Lantern_Festival_02.jpg | [보기](https://commons.wikimedia.org/wiki/File:Seoul_Lantern_Festival_02.jpg) |
| O-I30 | 축제·행사 | Seoul Lantern Festival 04.jpg | CC BY-SA 4.0 | https://thumb.wikimedia.org/wikipedia/commons/thumb/2/2b/Seoul_Lantern_Festival_04.jpg/1280px-Seoul_Lantern_Festival_04.jpg | [보기](https://commons.wikimedia.org/wiki/File:Seoul_Lantern_Festival_04.jpg) |

## 3. 시험 예시

```bash
curl -s -X POST http://127.0.0.1:9100/classify -H 'Content-Type: application/json' \
  -d '{"source_type": "image", "path": "https://thumb.wikimedia.org/wikipedia/commons/thumb/8/88/Firing_M1_Abrams_tank%2C_Marine_Corps_Base_Camp_Pendleton.JPG/1280px-Firing_M1_Abrams_tank%2C_Marine_Corps_Base_Camp_Pendleton.JPG"}'
```
