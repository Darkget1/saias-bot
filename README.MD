# saias-bot

마비노기 모바일 카카오톡 Iris 봇. 운영은 Ubuntu PC2의 `iris2.service`에서 담당한다.

## 다른 PC에서 이어서 작업하기

```powershell
git clone https://github.com/Darkget1/saias-bot.git
Set-Location saias-bot
git status -sb
py -3.12 -B -m unittest discover -s tests -v
```

기존 복사본은 변경사항을 확인한 뒤 `git pull --ff-only origin main`으로 갱신한다. Python 3.14에서도 현재 테스트를 실행할 수 있다. 전체 봇 실행에는 별도 운영 환경이 필요하다.

1. [대화 요약과 작업 이력](docs/HANDOFF.md)
2. [새 PC SSH 등록, 운영 확인, 배포와 복구](docs/PC2.md)
3. [구글 시트와 룬 DB 관리](RUNE_DB.md)
4. [심구 알림](DEEP_HOLE_ALERT_COMMANDS.md)

Codex에서 저장소 루트를 열고 새 대화에 다음과 같이 요청한다.

> AGENTS.md와 docs/HANDOFF.md, docs/PC2.md를 읽고 이전 작업을 이어가자. 먼저 GitHub와 PC2 버전, 서비스 상태, 룬 시트와 DB 차이만 확인해줘.
