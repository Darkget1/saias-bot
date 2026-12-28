# PC2 접속과 배포

운영 호스트는 Ubuntu PC2다. 동일 사설망이나 이미 구성된 VPN에서 연결한다. GitHub 접근 권한만으로 SSH 인증이 되지는 않는다. 외부에 SSH, ADB, Iris 포트를 새로 개방할 필요가 없다.

## 새 Windows PC의 첫 연결

PowerShell에서 OpenSSH 클라이언트를 사용한다. 같은 이름의 키가 있으면 덮어쓰지 않는다.

```powershell
New-Item -ItemType Directory -Force "$HOME/.ssh" | Out-Null
if (-not (Test-Path "$HOME/.ssh/id_ed25519_pc2")) {
    ssh-keygen -t ed25519 -f "$HOME/.ssh/id_ed25519_pc2" -C "$env:COMPUTERNAME-pc2"
}
Get-Content "$HOME/.ssh/id_ed25519_pc2.pub"
```

새 PC에서 출력한 **공개키 한 줄만** 기존에 접속되는 PC 또는 서버 관리자에게 전달한다. 개인키는 새 PC에만 둔다. 기존 PC의 `ssh pc2` 세션이나 서버 콘솔에서 pc2 계정으로 아래를 실행하고 공개키를 붙여 넣는다. 기존 등록 키는 유지된다.

```bash
install -d -m 700 ~/.ssh
touch ~/.ssh/authorized_keys
chmod 600 ~/.ssh/authorized_keys
read -r -p '새 PC의 공개키 한 줄 입력 > ' newkey
if [[ "$newkey" == ssh-ed25519\ * ]] && ssh-keygen -lf - <<< "$newkey"; then
    grep -qxF -- "$newkey" ~/.ssh/authorized_keys || printf '\n%s\n' "$newkey" >> ~/.ssh/authorized_keys
fi
unset newkey
```

새 PC의 `~/.ssh/config`에 아래 항목을 추가한다. 기존 pc2 항목이 있으면 중복 생성하지 않는다. IP는 인수인계 당시의 사설망 주소다.

```sshconfig
Host pc2
    HostName 192.168.0.10
    User pc2
    Port 22
    IdentityFile ~/.ssh/id_ed25519_pc2
    IdentitiesOnly yes
    UserKnownHostsFile ~/.ssh/known_hosts.pc2
```

첫 연결 시 ED25519 호스트 키 지문을 대조한다. 점검 당시 값은 `SHA256:Yau2yvhailGXSA6Ewi2He6n39JPp3GXlp6qjQI8xfSU`였다. 다르면 접속을 중단하고 기존에 신뢰하는 서버 콘솔에서 `ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub`로 확인한다.

```powershell
ssh pc2 hostname
ssh pc2 'cd /home/pc2/bot/saias-bot2 && bash scripts/check_pc2.sh --sheet'
```

점검은 서비스, ADB, 운영 DB를 조회한다. `--sheet`를 생략하면 Google에 접속하지 않는다. SSH 키에 암호가 설정돼 있으면 본인이 직접 입력하거나 OS의 SSH 에이전트에 등록한다.

## 코드 배포 요청이 있을 때

로컬 테스트와 푸시 후 `git rev-parse HEAD`로 배포할 커밋을 확인한다. `ssh pc2`로 접속해 아래 명령을 순서대로 실행한다. 로컬 변경이나 충돌이 있으면 중단하고 먼저 확인한다. 추적되지 않는 운영 파일은 그대로 둔다.

```bash
cd /home/pc2/bot/saias-bot2
git status -sb
git fetch origin main
git log -1 --oneline origin/main
```

원격이 배포할 커밋과 일치할 때만 진행한다. 테스트에 실패하면 재시작하지 않는다.

```bash
git merge --ff-only origin/main &&
venv/bin/python -B -m unittest discover -s tests -v &&
sudo systemctl restart iris2.service
systemctl status iris2.service --no-pager
bash scripts/check_pc2.sh
```

운영 Python은 3.12.3이다. sudo는 대화형 인증이 필요할 수 있다. 이전 배포에서는 서비스 소유자 pc2가 `Restart=always`, 대기 5초, MainPID와 작업 경로를 확인한 뒤 해당 프로세스만 정상 종료하여 systemd가 다시 시작했다. 이전 PID는 재사용하지 않는다. 재시작 후 새 PID가 유지되는지와 오류를 확인한다.

```bash
journalctl -u iris2.service --since "5 minutes ago" --no-pager | grep -E 'Traceback|Error|심구알림|어구알림|전송실패'
```

운영 DB는 작업 폴더 루트의 `iris.db`다. `bots/iris.db`와 구분한다. `.env`, DB와 백업, venv, res, 사용자 내보내기 파일은 서버에 보존한다. 이전 코드로 되돌릴 때에는 호환성과 DB 변경 여부를 먼저 확인하고 검증한 revert 커밋을 배포한다.

## 마도 저항 거래소 API 키 등록

[모비라이프 OpenAPI](https://mabimobi.life/openapi)에서 키를 발급한 뒤 PC2의 `/home/pc2/bot/saias-bot2/.env`에 `MOBILIFE_API_KEY=발급받은키`를 한 줄로 저장한다. `ssh -t pc2 'nano /home/pc2/bot/saias-bot2/.env'`로 열 수 있다. 키를 바꾼 뒤 봇 서비스를 재시작해야 읽어 온다.

봇은 매일 오전 4시(한국 시간)에 시세를 갱신한다. 첫 실행에 저장된 시세가 없으면 곧바로 갱신한다. `/마도저항반지 550 700` 응답의 시세 조회 시각으로 적용 여부를 확인한다.

## Android Iris가 내려간 경우에만

일반 코드 배포에는 아래 과정이 필요 없다. PC2에서 여러 ADB 기기가 함께 동작하므로 전체 ADB 서버를 종료하지 않는다.

기존 로컬 초안 `bots/start_redroid2_iris.sh`도 보관했다. 이 초안은 Android 패키지를 추측해 실행하며 기본 설정에서 봇을 재시작한다. Bash 문법만 검증했으므로 자동 실행에 등록하지 않았다. PC2에서 확인한 외부 도구는 아래의 `~/bot/iris_control`이다.

```bash
cd /home/pc2/bot
sudo docker start redroid2
adb connect 127.0.0.1:5556
adb -s 127.0.0.1:5556 get-state
./iris_control start 127.0.0.1:5556
```

기기 상태가 device이고 Iris가 호스트 3001번 포트에서 응답하는지 확인한 뒤 `sudo systemctl restart iris2.service`를 실행한다. 컨테이너 포트는 5555와 3000이다. `iris_control`의 두 번째 인자는 ADB 기기 주소다. 숫자 2 또는 셸 리다이렉션이 되는 화살표 표기는 사용하지 않는다.
