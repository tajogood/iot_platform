import * as React from 'react'
import {packages,version} from './agentPackages'

const targets={Windows:'Windows',Linux:'Linux',Darwin:'macOS'}
type OS=keyof typeof targets
export function Downloads({trial=false}:{trial?:boolean}){
  const [os,choose]=React.useState<OS>('Windows')
  const win=os==='Windows'
  const file='larix-http-'+version+'-'+targets[os]+'.zip'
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
      <b>HTTP 전송기 · 현장 PC용</b>
      <p>별도 수집 프로그램이 넘긴 측정값을 저장하고 서버에 전송합니다. 연결이 끊기면 재시도합니다.</p>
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
        <li>기존 전송기를 종료하고 아래 명령으로 시작하세요.
          <code>{win?'"%USERPROFILE%\\.larix-iot\\'+version+'\\start.cmd"':'sh ~/.larix-iot/'+version+'/start.sh'}</code></li>
        <li>운영 서버 HTTPS 주소, 게이트웨이 ID, 장비 키를 입력하세요. 실행 창을 유지하고 원격 관리에서 버전을 확인하세요.</li>
      </ol>
      <details><summary>파일 검증과 업데이트</summary>
        SHA-256<code>{packages[os].sha}</code>
        <p>새 버전은 별도 폴더에 설치됩니다. 이전 버전으로 돌아가려면 현재 프로그램을 종료하고 이전 폴더에서 시작하세요. 기존 사용자 지정 저장 경로는 GATEWAY_STATE로 유지하세요.</p>
      </details>
      <p className="meta">Modbus·BACnet 직접 폴링 및 MQTT 전송은 별도 Docker 수집기와 장비 인증서가 필요합니다.</p>
    </div>
  </details>
}
