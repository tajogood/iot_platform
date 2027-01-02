import * as React from 'react'
import {packages,version} from './agentPackages'
import {linux} from './debPackages'

const targets={'ubuntu24.04':'Ubuntu 24.04 LTS','ubuntu22.04':'Ubuntu 22.04 LTS',
  debian13:'Debian 13',debian12:'Debian 12',Windows:'Windows · 테스트용'}
type OS=keyof typeof targets
const decode=(value:string)=>Uint8Array.from(atob(value),c=>c.charCodeAt(0))

export function Downloads({trial=false}:{trial?:boolean}){
  const [os,choose]=React.useState<OS>('ubuntu24.04')
  const [error,fail]=React.useState('')
  const win=os==='Windows'
  const file='larix-edge-'+version+'-'+os+(win?'.zip':'.deb')
  const sha=win?packages.Windows.sha:linux.targets[os].sha
  async function download(){
    fail('')
    try{
      const blob=win?new Blob([decode(packages.Windows.data)],{type:'application/zip'}):
        new Blob([decode(linux.targets[os].prefix),decode(linux.body)],{type:'application/vnd.debian.binary-package'})
      if(!win&&linux.version!==version)throw Error()
      if(window.crypto?.subtle){
        const hash=await crypto.subtle.digest('SHA-256',await blob.arrayBuffer())
        if(Array.from(new Uint8Array(hash),b=>b.toString(16).padStart(2,'0')).join('')!==sha)throw Error()
      }
      const a=document.createElement('a')
      a.href=URL.createObjectURL(blob)
      a.download=file
      document.body.appendChild(a)
      a.click()
      a.remove()
      setTimeout(()=>URL.revokeObjectURL(a.href),30000)
    }catch{fail('패키지를 확인할 수 없습니다. 화면을 새로고침하고 다시 시도하세요.')}
  }
  return <details className="autoRules">
    <summary>게이트웨이 프로그램 다운로드 · v{version}</summary>
    <div className="outputs">
      <b>통합 에이전트 · 설치 및 연결 진단</b>
      <p>현장 PC의 운영체제를 선택하세요. 최초 설치에는 인터넷 연결이 필요합니다.</p>
      {trial&&<p><strong>체험판에서는 설치 파일만 받을 수 있습니다.</strong> 연결 진단에는 운영 서버에서 발급한 장비 키가 필요합니다.</p>}
      <div className="choices">
        <label>설치할 OS　<select value={os} onChange={e=>{choose(e.target.value as OS);fail('')}}>
          {(Object.keys(targets) as OS[]).map(k=><option value={k} key={k}>{targets[k]}</option>)}
        </select></label>
        <button type="button" onClick={download}>{win?'Windows ZIP':'Linux DEB'} 다운로드 ↓</button>
      </div>
      {error&&<p role="alert">{error}</p>}
      <div className="meta">{file} · {win?'Python 3.10 이상과 py 실행기 필요':'아키텍처 공용 · 설치 전 배포판과 버전 자동 확인'}</div>
      <ol>
        <li>운영 서버에서 HTTP PUSH 게이트웨이를 등록하고 장비 키를 보관하세요.</li>
        {win?<li>압축을 풀고 setup.cmd를 실행하세요.</li>:<li>DEB 파일을 열어 설치한 뒤 앱 메뉴에서 <b>라릭 게이트웨이 설치</b>를 실행하세요.
          <details><summary>터미널 또는 SSH로 설치</summary>
            <p>다운로드한 폴더에서 실행하세요. 두 번째 명령은 일반 사용자 권한으로 실행합니다.</p>
            <code style={{whiteSpace:'pre-wrap'}}>{'sudo apt install ./'+file+'\nlarix-setup'}</code>
            <p>화면이 없는 서버는 출력된 설치 주소의 포트 번호로 내 PC에서 SSH 로컬 포워딩을 연결한 뒤 해당 주소를 여세요. 주소는 15분 동안 유효하며 공유하지 마세요.</p>
            <code>ssh -L 포트:127.0.0.1:포트 사용자@서버</code>
          </details></li>}
        <li>설치 마법사에 서버 주소, ID, 키를 입력하고 사용할 통신 방식만 설정하세요.</li>
        <li>연결 진단을 통과하면 설정을 저장하세요. 자동 실행은 선택 사항입니다.</li>
        <li>센서 관리에서 현장 에이전트를 선택하고 센서를 등록하세요.</li>
      </ol>
      <p>{win?'자동 실행 시 로그인 후 시작합니다.':'Linux 사용자 서비스로 실행합니다. 로그인 전 부팅 실행에는 linger 설정이 필요합니다.'} 기존 설정은 덮어쓰지 않습니다.</p>
      <details open><summary>현장 콘솔 열기 · 중앙 서버 연결 없이 사용</summary>
        <p>{win?'압축을 푼 폴더의 console.cmd를 실행하세요.':'앱 메뉴에서 라릭 현장 콘솔을 열거나 터미널에서 larix-console을 실행하세요.'} 설치 후 수집기를 한 번 이상 실행해야 합니다.</p>
        <p>v1.10 서비스는 수집 및 전송 정지를 감시합니다. 원격 관리에서 재시작과 통신 복구 상태를 확인하세요.</p>
        <p>통신 설정에서 Modbus TCP 장비, BACnet/IP 장비와 RS-485 회선을 합해 최대 64개까지 추가하세요. v1.9부터 현장에서 허용한 Modbus TCP 주소와 RS-485 통신 조건을 중앙에서 변경할 수 있습니다. v1.8부터 원격 관리에서 Modbus 센서를 한 번 읽어 원본 레지스터와 응답 시간을 확인할 수 있습니다. 현장 콘솔에서 Modbus 읽기 시도와 재시도 대기 장비 수를 확인하세요. RS-485는 포트당 한 번만 등록하고 센서마다 장치 번호를 지정하세요. 다음 상태 보고 후 센서 등록 화면에서 장비 ID를 선택할 수 있습니다. 출력된 주소는 60분 동안만 유효합니다. 원격 접속은 위 SSH 방식으로 연결하세요.</p>
      </details>
      <details><summary>PC 교체 · 설정 백업 및 복원</summary>
        <ol>
          <li>기존 PC에서 현장 콘솔 → 통신 설정 → <b>설정 백업 다운로드</b>를 누르세요. 내부 주소가 포함된 JSON 파일을 안전한 곳에 보관하세요.</li>
          <li>미전송 데이터를 모두 전송하고 기존 수집기를 중지하세요. 게이트웨이 관리에서 기존 ID의 키를 재발급하면 이전 키는 즉시 만료됩니다.</li>
          <li>새 PC에 설치하고 같은 서버 주소와 게이트웨이 ID, 새 키를 입력하세요. 설치 마법사의 <b>PC 교체 · 설정 복원</b>에서 파일을 선택하세요.</li>
          <li>로컬 IP와 직렬 포트를 확인하고 MQTT 인증 정보와 OTA 공개키를 다시 입력하세요. 연결 진단 후 저장하세요.</li>
          <li>첫 상태 보고 후 기존 센서 배정과 새 측정값을 확인하세요. 중앙에서 통신 설정을 변경하려면 현장에서 다시 허용하세요.</li>
        </ol>
        <p>중앙에 파일을 올리지 않습니다. 기존 PC에서 복원할 때는 현장 콘솔의 복원 미리보기에서 변경 내용을 확인한 뒤 적용하세요.</p>
      </details>
      <details><summary>파일 검증과 업데이트</summary>
        SHA-256<code>{sha}</code>
        <p>기존 장비는 원격 관리에서 서명된 버전으로 업데이트하세요. 원격 업데이트에는 현장 공개키와 서버의 서명 패키지가 필요합니다.</p>
      </details>
    </div>
  </details>
}
