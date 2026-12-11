"""A single staff-code control with a fixed prefix and seven digit cells."""

import streamlit as st


_STAFF_CODE = dict(
    html="""
      <label class="code-label">工号</label>
      <div class="code-control" role="group" aria-label="工号输入框">
        <span class="code-prefix">MK-</span>
        <div class="code-digits"></div>
      </div>
      <div class="code-error" role="status"></div>
      <button class="code-login" type="button">登录</button>
    """,
    css="""
      :host {font-family:var(--st-font);color:#30263c}
      .code-label {display:block;margin-bottom:10px;font-size:14px}
      .code-control {display:flex;align-items:center;gap:8px;padding:12px 10px;
        background:#fff;border:1px solid #d9d6d3;border-radius:6px}
      .code-control:focus-within {border-color:#713b9e}
      .code-prefix {font-size:18px;font-weight:700;white-space:nowrap}
      .code-digits {display:grid;grid-template-columns:repeat(7,minmax(0,1fr));gap:4px;flex:1;min-width:0}
      .code-digit {width:100%;min-width:0;box-sizing:border-box;border:0;border-bottom:2px solid #8887;
        border-radius:3px;padding:8px 0;background:transparent;color:inherit;text-align:center;
        font-family:inherit;font-size:19px;outline:none}
      .code-digit:focus {border-bottom-color:#713b9e;background:#f1ebf6}
      .code-error {font-size:13px;font-weight:500;color:#b83148;min-height:18px;margin-top:6px}
      .code-login {width:100%;border:0;border-radius:6px;padding:11px;background:linear-gradient(120deg,#623394,#8b4dc4);
        color:#fff!important;font-family:inherit;font-size:15px;cursor:pointer}
      .code-login:disabled {cursor:wait}
      .code-login[aria-busy="true"]::before {content:'';display:inline-block;
        width:12px;height:12px;margin-right:8px;vertical-align:-1px;
        border:2px solid #ffffff66;border-top-color:#fff;border-radius:50%;
        animation:login-spin .8s linear infinite}
      @keyframes login-spin {to {transform:rotate(360deg)}}
    """,
    js="""
      export default function(component) {
        const {parentElement, setTriggerValue, data} = component;
        const group = parentElement.querySelector('.code-digits');
        const error = parentElement.querySelector('.code-error');
        const button = parentElement.querySelector('.code-login');
        if (!group.children.length) {
          for (let i=0;i<7;i++) {
            const input=document.createElement('input');
            input.type='password';input.inputMode='numeric';input.maxLength=1;
            input.className='code-digit';input.setAttribute('aria-label',`工号第${i+1}位`);
            input.autocomplete='off';
            group.appendChild(input);
          }
        }
        const inputs=Array.from(group.children);
        inputs.forEach(input=>{input.type='password';input.autocomplete='off';});
        let pending=false, retryTimer;
        const reset=()=>{
          pending=false;button.disabled=false;button.textContent='登录';
          button.removeAttribute('aria-busy');inputs.forEach(input=>input.disabled=false);
        };
        reset();error.textContent=data?.error || '';
        if(data?.error && group.dataset.errorAttempt!==String(data.attempt)) {
          inputs.forEach(input=>input.value='');
          group.dataset.errorAttempt=String(data.attempt);
          inputs[0].focus();
        }
        const submit=()=>{
          if(pending) return;
          const value=inputs.map(input=>input.value).join('');
          if (!/^[0-9]{7}$/.test(value)) {
            error.textContent='请输入7位数字工号';
            (inputs.find(input=>!input.value)||inputs[0]).focus();return;
          }
          pending=true;button.disabled=true;button.textContent='正在登录…';
          button.setAttribute('aria-busy','true');inputs.forEach(input=>input.disabled=true);
          error.textContent='';setTriggerValue('submitted', value);
          retryTimer=setTimeout(()=>{reset();error.textContent='暂未收到登录结果，请重试。';},12000);
        };
        inputs.forEach((input,index)=>{
          input.oninput=()=>{
            input.value=input.value.replace(/[^0-9]/g,'').slice(-1);
            error.textContent='';
            if(input.value && index<6) inputs[index+1].focus();
          };
          input.onfocus=()=>input.select();
          input.onpaste=(event)=>{
            event.preventDefault();
            const digits=(event.clipboardData.getData('text')||'').replace(/[^0-9]/g,'');
            const start=digits.length===7?0:index;
            digits.slice(0,7-start).split('').forEach((digit,offset)=>inputs[start+offset].value=digit);
            inputs[Math.min(6,start+digits.length)].focus();error.textContent='';
          };
          input.onkeydown=(event)=>{
            if(event.key==='Backspace' && !input.value && index>0) {inputs[index-1].value='';inputs[index-1].focus();event.preventDefault();}
            if(event.key==='ArrowLeft' && index>0) {inputs[index-1].focus();event.preventDefault();}
            if(event.key==='ArrowRight' && index<6) {inputs[index+1].focus();event.preventDefault();}
            if(event.key==='Enter') {submit();event.preventDefault();}
          };
        });
        button.onclick=submit;
        return ()=>{clearTimeout(retryTimer);reset();button.onclick=null;inputs.forEach(input=>{input.value='';input.oninput=null;input.onfocus=null;input.onpaste=null;input.onkeydown=null;});};
      }
    """,
)


_KPOS_STAFF_CODE = dict(
    html="""
      <form class="kpos-code" novalidate>
        <label for="kpos-code-number">工号</label>
        <div class="code-control">
          <span class="code-prefix" aria-hidden="true">MK-</span>
          <input id="kpos-code-number" type="password" inputmode="numeric"
                 maxlength="7" autocomplete="off" spellcheck="false"
                 aria-label="工号（MK- 后面的七位数字）" aria-describedby="kpos-code-hint kpos-code-error">
          <button type="button" class="code-reveal" aria-label="显示工号" aria-pressed="false">
            <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor"
                 stroke-width="1.7" aria-hidden="true">
              <path d="M2 12s3.6-6 10-6 10 6 10 6-3.6 6-10 6-10-6-10-6z"/>
              <circle cx="12" cy="12" r="2.5"/>
            </svg>
          </button>
        </div>
        <p id="kpos-code-hint">工号以 MK- 开头，只填后面的 7 位数字。</p>
        <p id="kpos-code-error" role="status"></p>
        <button class="code-login" type="submit" disabled>进入</button>
      </form>
    """,
    css="""
      :host { font-family: var(--st-font, sans-serif); color: #2d2a3c; }
      label { display: block; margin-bottom: .5rem; font-size: .9rem; font-weight: 700; }
      .code-control { display: flex; align-items: center; gap: .65rem; min-height: 3.2rem;
        border: 1px solid #c7bad9; border-radius: .65rem; background: #fff; padding: 0 .7rem 0 .9rem; }
      .code-control:focus-within { border-color: #6d53a2; box-shadow: 0 0 0 3px #6d53a224; }
      .code-prefix { font-size: 1.05rem; font-weight: 800; color: #4a3967;
        border-right: 1px solid #e1dae9; padding-right: .65rem; }
      input { width: 100%; min-width: 0; border: 0; outline: 0; padding: .55rem 0;
        background: transparent; color: #262337; font: inherit; font-size: 1.12rem; letter-spacing: .18em; }
      .code-reveal { display: grid; place-items: center; color: #625b72; background: transparent;
        border: 0; border-radius: .35rem; flex: 0 0 2.2rem; height: 2.2rem; cursor: pointer; }
      .code-reveal:hover, .code-reveal[aria-pressed="true"] { background: #f1ecf7; color: #584182; }
      #kpos-code-hint { color: #625d70; margin: .55rem 0 .9rem; font-size: .8rem; line-height: 1.45; }
      #kpos-code-error { color: #a32b46; margin: 0 0 .8rem; font-size: .86rem; }
      #kpos-code-error:empty { display: none; }
      .code-login { width: 100%; min-height: 3.2rem; border: 0; border-radius: .65rem;
        background: #6950a3; color: #fff; font: inherit; font-size: .94rem; font-weight: 700; cursor: pointer; }
      .code-login:hover:not(:disabled) { background: #583f91; }
      .code-login:disabled { cursor: not-allowed; background: #e1dce8; color: #625b70; }
      .code-login[aria-busy="true"] { cursor: wait; background: #6950a3; color: #fff; }
      button:focus-visible { outline: 2px solid #6950a3; outline-offset: 2px; }
    """,
    js="""
      export default function({parentElement, setTriggerValue, data}) {
        const form = parentElement.querySelector('form');
        const input = parentElement.querySelector('input');
        const reveal = parentElement.querySelector('.code-reveal');
        const button = parentElement.querySelector('.code-login');
        const error = parentElement.querySelector('[role="status"]');
        let pending = false;
        let timeout;
        const digits = value => value.replace(/[^0-9]/g, '').slice(0, 7);
        const syncButton = () => {
          button.disabled = pending || input.value.length !== 7;
          input.readOnly = pending;
          reveal.disabled = pending;
          button.textContent = pending ? '正在登录…' : '进入';
          if (pending) button.setAttribute('aria-busy', 'true');
          else button.removeAttribute('aria-busy');
        };
        const mask = () => {
          input.type = 'password';
          reveal.setAttribute('aria-label', '显示工号');
          reveal.setAttribute('aria-pressed', 'false');
        };
        const setInput = value => {
          input.value = digits(value);
          error.textContent = '';
          syncButton();
        };
        mask();
        error.textContent = data?.error || '';
        if (data?.error && form.dataset.errorAttempt !== String(data.attempt)) {
          form.dataset.errorAttempt = String(data.attempt);
          input.value = '';
          input.focus();
        }
        syncButton();
        input.oninput = () => setInput(input.value);
        input.onpaste = event => {
          event.preventDefault();
          if (!pending) setInput(event.clipboardData.getData('text'));
        };
        reveal.onclick = () => {
          if (input.type === 'text') mask();
          else {
            input.type = 'text';
            reveal.setAttribute('aria-label', '隐藏工号');
            reveal.setAttribute('aria-pressed', 'true');
          }
        };
        form.onsubmit = event => {
          event.preventDefault();
          if (pending || !/^[0-9]{7}$/.test(input.value)) return;
          const value = input.value;
          mask();
          pending = true;
          error.textContent = '';
          syncButton();
          setTriggerValue('submitted', value);
          timeout = setTimeout(() => {
            pending = false;
            syncButton();
            error.textContent = '暂未收到登录结果，请重试。';
          }, 12000);
        };
        return () => {
          clearTimeout(timeout);
          form.onsubmit = input.oninput = input.onpaste = reveal.onclick = null;
          input.value = '';
          mask();
        };
      }
    """,
)


def staff_code_input(feedback=None, *, kpos_layout=False):
    name = "kpos_staff_code" if kpos_layout else "thais_staff_code"
    content = _KPOS_STAFF_CODE if kpos_layout else _STAFF_CODE
    component = st.components.v2.component(name, **content)
    result = component(key="staff_code_control", data=feedback or {},
                       on_submitted_change=lambda: None)
    return getattr(result, "submitted", None)
