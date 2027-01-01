import * as React from 'react'
import {packages,version} from './agentPackages'

const targets={Windows:'Windows',Linux:'Linux',Darwin:'macOS'}
type OS=keyof typeof targets
export function Downloads({trial=false}:{trial?:boolean}){
  const [os,choose]=React.useState<OS>('Windows')
  const win=os==='Windows'
  const file='larix-edge-'+version+'-'+targets[os]+'.zip'
  function download(){
    const bytes=Uint8Array.from(atob(packages[os].data),c=>c.charCodeAt(0))
    const a=document.createElement('a')
    a.href=URL.createObjectURL(new Blob([bytes],{type:'application/zip'}))
    a.download=file
    document.body.appendChild(a)
    a.click()
    a.remove()
    setTimeout(()=>URL.revokeObjectURL(a.href),30000)
  }
  return <details className="autoRules">
    <summary>게이트웨이 프로그램 다운로드 · v{version}</summary>
    <div className="outputs">
      <b>통합 에이전트 · 현장 PC용</b>
      <p>Modbus TCP와 BACnet/IP를 읽고 MQTT를 구독해 HTTPS로 전송합니다. 연결이 끊기면 재시도합니다.</p>
      {trial&&<p><strong>체험판에서는 설치 파일만 받을 수 있습니다.</strong> 장비 연결에는 운영 서버와 해당 서버에서 발급한 키가 필요합니다.</p>}
      <div className="choices">
        <label>설치할 OS　<select value={os} onChange={e=>choose(e.target.value as OS)}>
          {(Object.keys(targets) as OS[]).map(k=><option value={k} key={k}>{targets[k]}</option>)}
        </select></label>
        <button type="button" onClick={download}>{targets[os]} ZIP 다운로드 ↓</button>
      </div>
      <div className="meta">{file} · Python 3.10 이상{win?' (py 실행기 포함)':''} · x64 / ARM64 공용 소스</div>
      <ol>
        <li>운영 서버에서 HTTP PUSH 게이트웨이를 등록하고 장비 키를 보관하세요.</li>
        <li>압축을 풀고 {win?'install.cmd를 실행하세요.':'해당 폴더의 터미널에서 sh install.sh를 실행하세요.'}</li>
        <li>기존 전송기를 종료하고 설치된 폴더에서 아래 명령을 차례로 실행하세요.
          <code style={{whiteSpace:'pre-wrap'}}>{(win?'cd /d "%USERPROFILE%\\.larix-iot\\'+version+'"':'cd ~/.larix-iot/'+version)+'\n'+['-m pip install -r requirements.txt','service.py setup','service.py enable'].map(cmd=>(win?'py -3 ':'python3 ')+cmd).join('\n')}</code></li>
        <li>설정 시 운영 서버 주소, 장비 ID와 키, 현장 장비 주소를 입력하세요. 미사용 항목은 Enter로 건너뜁니다.</li>
        <li>센서 관리에서 현장 에이전트 통신 방식을 선택하면 다음 상태 보고부터 시험 수집합니다.</li>
      </ol>
      <p>{os==='Linux'?'systemd 사용자 서비스로 시작합니다. 로그인 전 부팅 실행은 linger 설정이 필요합니다.':'사용자 로그인 시 실행합니다.'} 수동 실행은 service.py run, 자동 실행 해제는 service.py disable을 사용하세요.</p>
      <details><summary>파일 검증과 업데이트</summary>
        SHA-256<code>{packages[os].sha}</code>
        <p>새 버전은 별도 폴더에 설치됩니다. 이전 버전으로 돌아가려면 현재 프로그램을 종료하고 이전 폴더에서 시작하세요. 통합 모드 저장소는 사용자 홈의 .larix-iot/state입니다. 기존 사용자 지정 대기열은 전송 완료 후 전환하세요.</p>
      </details>
      <p className="meta">원격 업데이트에는 현장 공개키와 운영 서버의 서명 패키지가 필요합니다. start 스크립트는 기존 HTTP 전송 전용입니다.</p>
    </div>
  </details>
}
