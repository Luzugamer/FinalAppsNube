import http from 'k6/http';
import { check, fail, sleep } from 'k6';
import exec from 'k6/execution';
import { Counter, Rate } from 'k6/metrics';

const CASES = new Set(['C01','C02','C03','C04','E01','E02','E03','E04',
                       'P01','P02','P03','P04','R01','R02','R03','R04']);
const fixturePath = __ENV.FIXTURE;
if (!fixturePath) throw new Error('Falta -e FIXTURE=k6/fixtures/C01_run.json');
const fixture = JSON.parse(open('../' + fixturePath));
const base = (__ENV.BASE_URL || fixture.base || '').replace(/\/+$/, '');
if (!base) throw new Error('Falta BASE_URL');
const password = __ENV.TEST_PASS;
if (!password) throw new Error('Falta TEST_PASS');
const photo = open('../assets/photo_300kb.jpg', 'b');
const unexpected = new Rate('unexpected_error');
const leaks = new Counter('tenant_leaks');
const integrity = new Counter('integrity_violations');
const transactions = new Counter('business_transactions');
const sessions = {};
let sequence = 0;
let c04OrderCursor = 0;
let lastP01Pulse = -1;
const ownedServices = [];
let lifecycle = 'medicion';

function tag(caseId, tenant, op, phase) {
  return { caso:caseId, empresa:tenant, operacion:op, fase:phase || phaseFor(caseId) };
}
function phaseFor(caseId) {
  if(lifecycle!=='medicion') return lifecycle;
  const ms = Date.now() - exec.scenario.startTime;
  if (caseId[0] === 'C') {
    if (ms < 120000) return 'rampa';
    if (ms < 480000) return 'base';
    if (ms < 660000) return 'pico';
    return 'bajada';
  }
  if (caseId === 'E01') {
    if(ms<60000) return 'base';
    if(ms>=780000) return 'recuperacion';
    if(ms>=660000) return 'maximo_60';
    const step=Math.floor((ms-60000)/120000);
    const level=20+step*10;
    return `escalon_${level}${(ms-60000)%120000<5000?'_subida':''}`;
  }
  if (caseId[0] === 'P') {
    if(ms<60000) return 'base';
    if(ms>=660000) return 'observacion_final';
    const cycle=Math.min(5,Math.floor((ms-60000)/100000));
    const local=(ms-60000)%100000;
    const level=cycle<3?40:60;
    const phase=local<5000?'subida':local<35000?'pico':
      local<40000?'bajada':'recuperacion';
    return `nivel_${level}_${phase}`;
  }
  if (caseId==='R01') {
    if(ms<120000) return 'rampa';
    if(ms>=780000) return 'bajada';
    return 'ventana_' + Math.min(5,Math.floor((ms-120000)/120000));
  }
  if (caseId==='R02'||caseId==='R04')
    return exec.scenario.name.startsWith('observacion') || ms>=720000
      ? 'recuperacion' : 'ventana_' + Math.min(5,Math.floor(ms/120000));
  if (caseId==='R03')
    return exec.scenario.name.startsWith('sesiones')
      ? 'ventana_' + Math.min(6,Math.floor(ms/120000))
      : exec.scenario.name;
  return exec.scenario.name;
}
function safeJson(r) { try { return r.json(); } catch (_) { return null; } }
function ensure(r, statuses, desc, caseId, tenant) {
  const ok = statuses.includes(r.status);
  check(r, { [desc]: () => ok }, { caso:caseId, empresa:tenant });
  if(lifecycle==='medicion') unexpected.add(!ok, tag(caseId, tenant, desc));
  if(!ok && lifecycle!=='medicion')
    fail(`${lifecycle}/${desc}: HTTP ${r.status} ${String(r.body).slice(0,180)}`);
  if (!ok && __ENV.FAIL_FAST === '1') fail(`${desc}: HTTP ${r.status} ${String(r.body).slice(0,180)}`);
  return ok;
}
function req(caseId, tenant, method, path, body, op, statuses=[200], opts={}) {
  const headers = { 'Content-Type':'application/json' };
  if (opts.token) headers.Authorization = `Bearer ${opts.token}`;
  const params = { headers, tags: {
    ...tag(caseId,tenant,op,opts.phase),
    tipo: lifecycle==='medicion'
      ? (opts.tipo || (op === 'login' ? 'login' : method === 'GET' ? 'lectura' : 'escritura'))
      : lifecycle,
    name: `${method} ${path.replace(/\d+/g, ':id')}`,
  }, responseCallback: http.expectedStatuses(...statuses) };
  if (opts.binary) params.responseType = 'binary';
  const payload = body === undefined || body === null ? null : JSON.stringify(body);
  const r = http.request(method, base+path, payload, params);
  ensure(r,statuses,op,caseId,tenant);
  return r;
}
function auth(caseId, tenant, role='admin', force=false) {
  const key = tenant+role;
  if (!sessions[key] || force || Date.now()-sessions[key].ts > 7*3600000) {
    const email = fixture.tenants[tenant].accounts[role];
    const r = req(caseId,tenant,'POST','/api/auth/login',
                  {email,password},'login',[200]);
    if (r.status !== 200) fail(`Login fallido para ${tenant}/${role}`);
    const json = safeJson(r);
    if (!json?.access_token || json.empresa_id !== fixture.tenants[tenant].id)
      fail(`Identidad de ${tenant}/${role} incorrecta`);
    sessions[key] = { token:json.access_token, ts:Date.now(), user:json };
  }
  return sessions[key];
}
function globalLogin(caseId) {
  const email=__ENV.SUPERADMIN_EMAIL, secret=__ENV.SUPERADMIN_PASS;
  if(!email || !secret) fail('Faltan credenciales del superadministrador para E04');
  const r=req(caseId,'GLOBAL','POST','/api/auth/login',
    {email,password:secret},'login',[200]);
  if(r.status===200 && safeJson(r)?.empresa_id!==null)
    integrity.add(1,tag(caseId,'GLOBAL','superadmin_no_global'));
}
function pick(array) { return array[Math.floor(Math.random()*array.length)]; }
function context(caseId, tenant, role='admin') {
  const d=fixture.tenants[tenant];
  return { caseId, tenant, d, token:auth(caseId,tenant,role).token };
}
function get(x,path,op='consultar') {
  return req(x.caseId,x.tenant,'GET',path,null,op,[200],{token:x.token});
}
function post(x,path,body,op='crear',statuses=[201]) {
  const r=req(x.caseId,x.tenant,'POST',path,body,op,statuses,{token:x.token});
  if((r.status===200||r.status===201) &&
     /^\/(api\/)(clients|equipment|services|products|payments|invoices|licenses)\//.test(path))
    transactions.add(1,tag(x.caseId,x.tenant,op));
  return r;
}
function id(r) { return r.status === 200 || r.status === 201 ? safeJson(r)?.id : null; }
function client(x) {
  const n=`${Date.now().toString(36)}${exec.vu.idInTest.toString(36)}${(sequence++).toString(36)}`;
  return id(post(x,'/api/clients/',{nombres:'Prueba',apellidos:fixture.run,
    documento:`K6${fixture.run.slice(0,8)}${n.slice(-10)}`,telefono:'999111222'},'crear_cliente'));
}
function equipment(x,cid) {
  return id(post(x,'/api/equipment/',{cliente_id:cid,tipo:'Laptop',
    marca:'K6',modelo:'Prueba'},'crear_equipo'));
}
function license(x,cid,eid) {
  return id(post(x,'/api/licenses/',{cliente_id:cid,equipo_id:eid,
    categoria:'OFFICE',nombre_producto:'K6 Office',
    clave_licencia:`K6-${fixture.run}-${Date.now()}-${sequence++}`,
    cantidad_dispositivos:1,es_permanente:true},'crear_licencia'));
}
function service(x,amount=100,cid=null,eid=null,photoUrl=null) {
  return id(post(x,'/api/services/',{cliente_id:cid||pick(x.d.clients),
    ...(eid ? {equipo_id:eid}:{}),tipo_servicio:'Reparación',
    descripcion:`K6 ${fixture.run}`,monto:amount,
    ...(photoUrl ? {imagen_url:photoUrl}:{})},'crear_orden'));
}
function c04Order(x) {
  const slot=Math.floor((exec.vu.idInTest-1)/2)+10*(c04OrderCursor++);
  return x.d.services[10+slot] || service(x,100);
}
function item(x,sid,pid,qty=1,statuses=[200]) {
  return post(x,`/api/services/${sid}/products`,{producto_id:pid,cantidad:qty},
              'consumir_repuesto',statuses);
}
function payment(x,sid,amount,statuses=[201]) {
  return post(x,'/api/payments/',{servicio_id:sid,monto:amount,
    metodo_pago:'EFECTIVO'},'registrar_pago',statuses);
}
function invoice(x,sid,serie=null,statuses=[201]) {
  const s=serie||(`K${(Date.now()%100000000).toString(36)}${(sequence++).toString(36)}`).slice(0,10);
  return post(x,'/api/invoices/',{servicio_id:sid,
    tipo_comprobante:'BOLETA',serie:s},'emitir_comprobante',statuses);
}
function invoiceRetry(x,sid,serie) {
  for(let attempt=0;attempt<3;attempt++) {
    const r=invoice(x,sid,serie,[201,400]);
    if(r.status===201 || String(safeJson(r)?.detail || '').includes('ya tiene')) return r;
    if(attempt<2) sleep(0.1+Math.random()*0.2);
  }
  return null;
}
function pdf(x,iid) {
  const r=req(x.caseId,x.tenant,'GET',`/api/invoices/${iid}/pdf`,
    null,'descargar_pdf',[200],{token:x.token,tipo:'pdf',binary:true});
  if (r.status===200 && String(r.headers['Content-Type']).indexOf('application/pdf')<0)
    integrity.add(1,tag(x.caseId,x.tenant,'pdf_invalido'));
  return r;
}
function image(x,complete=true) {
  const start=post(x,'/api/uploads/session/create',{},'crear_sesion_qr',[200]);
  const sid=safeJson(start)?.session_id;
  if (!sid) return;
  if (!complete) return sid;
  const r=http.post(base+`/api/uploads/session/${sid}/upload`,
    {file:http.file(photo,'photo.jpg','image/jpeg')},{
      tags:{...tag(x.caseId,x.tenant,'subir_foto'),tipo:'foto'},
      responseCallback:http.expectedStatuses(200),
  });
  ensure(r,[200],'subir_foto',x.caseId,x.tenant);
  if (r.status!==200) return;
  const url=safeJson(r)?.photo_url;
  if (!url || !url.startsWith(`/static/uploads/${x.d.id}/`)) {
    leaks.add(1,tag(x.caseId,x.tenant,'ruta_foto'));
    return;
  }
  req(x.caseId,x.tenant,'GET',url,null,'ver_foto_publica',[200],{tipo:'foto',binary:true});
  const orderId=service(x,0,null,null,url);
  if(!orderId) integrity.add(1,tag(x.caseId,x.tenant,'foto_no_asociada'));
  return sid;
}
function read(x) {
  const routes=['/api/dashboard/stats','/api/clients/','/api/services/',
                '/api/products/','/api/licenses/'];
  const route=pick(routes);
  const response=safeJson(get(x,route,'lectura_general'));
  if(Array.isArray(response) && response.some(record=>record.empresa_id!==x.d.id))
    leaks.add(1,tag(x.caseId,x.tenant,'lectura_otra_empresa'));
  if(route==='/api/dashboard/stats' && x.caseId[0]==='P' &&
     Number(response?.total_clientes)!==x.d.clients.length)
    integrity.add(1,tag(x.caseId,x.tenant,'panel_clientes_incorrecto'));
}
function mix(x,rejects=false) {
  const r=Math.random();
  if (r<0.50) read(x);
  else if(r<0.70) service(x);
  else if(r<0.80) {
    const sid=service(x,0);
    if(sid && x.d.products.length) item(x,sid,pick(x.d.products));
  } else if(r<0.90) {
    const sid=service(x,100);
    if(sid) payment(x,sid,20);
  } else get(x,'/api/auth/me','identidad');
  if(rejects && Math.random()<0.05) {
    if(Math.random()<0.5) {
      payment(x,pick(x.d.reserved.payment_orders),200,[400]);
    } else {
      item(x,pick(x.d.reserved.payment_orders),x.d.reserved.stock_product,1000,[400]);
    }
  }
}
function cross(caseId) {
  for(const [self,other] of [['A','B'],['B','A']]) {
    const x=context(caseId,self), foreign=fixture.tenants[other];
    for(let j=0;j<20;j++) {
      const r=post(x,'/api/services/',{cliente_id:foreign.clients[j%foreign.clients.length],
        tipo_servicio:'K6',descripcion:'Debe rechazarse',monto:0},
        'cruce_cliente',[404]);
      if(r.status===201) leaks.add(1,tag(caseId,self,'cruce_cliente'));
    }
    const listed=safeJson(get(x,'/api/clients/','aislamiento_lista'))||[];
    if(listed.some(v=>v.empresa_id!==x.d.id))
      leaks.add(1,tag(caseId,self,'aislamiento_lista'));
    if(foreign.services.length) {
      const s=req(caseId,self,'GET',`/api/services/${foreign.services[0]}`,
        null,'cruce_orden',[404],{token:x.token});
      if(s.status===200) leaks.add(1,tag(caseId,self,'cruce_orden'));
    }
    if(foreign.invoices.length) {
      for(let j=0;j<20;j++) {
        const p=req(caseId,self,'GET',
          `/api/invoices/${foreign.invoices[j%foreign.invoices.length]}/pdf`,
          null,'cruce_pdf',[404],{token:x.token});
        if(p.status===200) leaks.add(1,tag(caseId,self,'cruce_pdf'));
      }
    }
  }
}
function pause(sec=2) { sleep(sec); }

export function optionsFor(caseId) {
  if(!CASES.has(caseId) || fixture.case!==caseId)
    throw new Error(`Fixture ${fixture.case} incompatible con ${caseId}`);
  const options={
    setupTimeout:'5m', teardownTimeout:'5m',
    summaryTrendStats:['avg','min','med','p(90)','p(95)','p(99)','max'],
    thresholds:{
      unexpected_error:['rate<0.01'], tenant_leaks:['count==0'],
      integrity_violations:['count==0'],
      'http_req_duration{tipo:lectura}':['p(95)<2000'],
      'http_req_duration{tipo:login}':['p(95)<3000'],
      'http_req_duration{tipo:escritura}':['p(95)<3000'],
      'http_req_duration{tipo:pdf}':['p(95)<5000'],
      'http_req_duration{tipo:foto}':['p(95)<5000'],
      dropped_iterations:['count==0'],
    },
    scenarios:{},
  };
  const add=(name,spec)=>{options.scenarios[name]={exec:'default',tags:{caso:caseId,fase:name},...spec};};
  if(caseId[0]==='C') add('carga',{executor:'ramping-vus',startVUs:0,
    stages:[{duration:'2m',target:10},{duration:'6m',target:10},
            {duration:'3m',target:20},{duration:'1m',target:0}]});
  if(caseId==='E01') {
    const stages=[{duration:'1m',target:10}];
    for(let v=20;v<=60;v+=10) stages.push({duration:'5s',target:v},
      {duration:'1m55s',target:v});
    stages.push({duration:'2m',target:60},
      {duration:'5s',target:10},{duration:'1m55s',target:10});
    add('escalones',{executor:'ramping-vus',startVUs:10,stages});
  }
  if(caseId==='E02') for(let round=0;round<6;round++)
    for(const [j,batch] of [5,10,20,40].entries()) {
      const offset=round*120+j*30;
      const start=`${offset}s`;
      add(`r${round}_b${batch}_A`,{executor:'per-vu-iterations',
        vus:batch,iterations:1,startTime:start,maxDuration:'25s'});
      add(`r${round}_b${batch}_B`,{executor:'per-vu-iterations',
        vus:5,iterations:1,startTime:start,maxDuration:'25s'});
      for(const tenant of ['A','B'])
        add(`r${round}_b${batch}_check_${tenant}`,{executor:'per-vu-iterations',
          vus:1,iterations:1,startTime:`${offset+25}s`,maxDuration:'5s'});
    }
  if(caseId==='E02') add('observacion_final',{
    executor:'constant-vus',vus:2,duration:'30s',startTime:'11m30s'});
  if(caseId==='E03') for(let round=0;round<6;round++) {
    for(const tenant of ['A','B']) {
      add(`r${round}_pay_${tenant}`,{executor:'per-vu-iterations',
        vus:40,iterations:1,startTime:`${round*120}s`,maxDuration:'25s'});
      add(`r${round}_inv_${tenant}`,{executor:'per-vu-iterations',
        vus:20,iterations:1,startTime:`${round*120+30}s`,maxDuration:'25s'});
      add(`r${round}_dup_${tenant}`,{executor:'per-vu-iterations',
        vus:5,iterations:1,startTime:`${round*120+60}s`,maxDuration:'20s'});
      add(`r${round}_check_${tenant}`,{executor:'per-vu-iterations',
        vus:1,iterations:1,startTime:`${round*120+90}s`,maxDuration:'30s'});
    }
  }
  if(caseId==='E03') add('observacion_final',{
    executor:'constant-vus',vus:2,duration:'30s',startTime:'11m30s'});
  if(caseId==='E04') {
    add('fondo',{executor:'constant-vus',vus:10,duration:'10m'});
    for(const [i,rate] of [1,2,4,8].entries())
      add(`login_${rate}s`,{executor:'constant-arrival-rate',rate,
        timeUnit:'1s',duration:'2m30s',startTime:`${i*150}s`,
        preAllocatedVUs:rate*5,maxVUs:rate*15});
    add('recuperacion',{executor:'constant-vus',vus:10,duration:'2m',startTime:'10m'});
  }
  if(caseId[0]==='P') {
    const base=caseId==='P02'?0:10;
    const stages=[{duration:'1m',target:base}];
    for(const peak of [40,40,40,60,60,60]) {
      const target=caseId==='P02'?peak-10:peak;
      stages.push({duration:'5s',target},{duration:'30s',target},
                  {duration:'5s',target:base},{duration:'1m',target:base});
    }
    stages.push({duration:'1m',target:base});
    if(caseId==='P02') add('empresa_B_base',{executor:'constant-vus',vus:10,duration:'12m'});
    add('pulsos',{executor:'ramping-vus',startVUs:base,stages});
  }
  if(caseId==='R01') add('operacion',{
    executor:'ramping-vus',startVUs:0,
    stages:[{duration:'2m',target:10},{duration:'11m',target:10},
            {duration:'2m',target:0}]});
  if(caseId==='R02') {
    add('operacion',{executor:'constant-vus',vus:10,duration:'12m'});
    for(const tenant of ['A','B'])
      add(`observacion_${tenant}`,{executor:'constant-vus',vus:5,
        duration:'3m',startTime:'12m'});
  }
  if(caseId==='R03') {
    for(const tenant of ['A','B']) {
      add(`sesiones_${tenant}`,{executor:'constant-arrival-rate',
        rate:1,timeUnit:'10s',duration:'13m',preAllocatedVUs:5,maxVUs:20});
      add(`caducidad_${tenant}`,{executor:'per-vu-iterations',vus:1,
        iterations:1,maxDuration:'11m30s'});
      add(`reuso_${tenant}`,{executor:'per-vu-iterations',vus:1,
        iterations:1,maxDuration:'30s'});
    }
    add('observacion',{executor:'constant-vus',vus:1,
      duration:'2m',startTime:'13m'});
  }
  if(caseId==='R04') {
    add('lecturas',{executor:'constant-vus',vus:10,duration:'15m'});
    for(const [name,rate] of [['orden',10],['pago',10],
                              ['comprobante',5],['licencia',5],['foto',2]])
      add(name,{executor:'constant-arrival-rate',rate,timeUnit:'1m',
        duration:'12m',preAllocatedVUs:3,maxVUs:20});
  }
  return options;
}

export function setupFor(caseId) {
  lifecycle='preparacion';
  if(fixture.case!==caseId) fail('Caso y fixture no coinciden');
  for(const tenant of ['A','B']) {
    const s=auth(caseId,tenant);
    if(s.user.empresa_id!==fixture.tenants[tenant].id) fail('Empresa incorrecta');
    for(const role of ['tecnico','vendedor']) auth(caseId,tenant,role);
  }
  cross(caseId);
  return {caseId};
}

export function runCase(data) {
  const c=data.caseId, name=exec.scenario.name;
  const i=exec.scenario.iterationInTest;
  let tenant= name.endsWith('_A')?'A':name.endsWith('_B')?'B':
    (exec.vu.idInTest%2?'A':'B');
  if(c==='P02') tenant=name==='empresa_B_base'?'B':'A';
  if(c==='R04' && name!=='lecturas') tenant=i%2?'B':'A';
  const x=context(c,tenant);
  if(c==='C01') {
    if(Math.random()<0.10) auth(c,tenant,pick(['admin','tecnico','vendedor']),true);
    get(x,'/api/auth/me','identidad');
    const panel=safeJson(get(x,'/api/dashboard/stats','panel'));
    const clients=safeJson(get(x,'/api/clients/','clientes'));
    if(panel && clients && panel.total_clientes!==clients.length)
      integrity.add(1,tag(c,tenant,'conteo_panel'));
    pause(2+Math.random()*3);
  } else if(c==='C02') {
    const r=Math.random();
    if(r<0.70) { get(x,'/api/clients/','clientes');get(x,'/api/equipment/','equipos'); }
    else if(r<0.90) {const cid=client(x);if(cid) equipment(x,cid);}
    else {
      const j=Math.floor(Math.random()*x.d.equipment.length);
      license(x,x.d.clients[j],x.d.equipment[j]);
    }
    pause(2+Math.random()*3);
  } else if(c==='C03') {
    const r=Math.random();
    if(r<0.40) {
      const sid=service(x,100);
      if(sid) ownedServices.push(sid);
    }
    else if(r<0.60 && x.d.services.length)
      req(c,tenant,'PATCH',`/api/services/${pick(ownedServices.length && Math.random()<0.7 ? ownedServices : x.d.services)}/status`,
          {estado:'DIAGNOSTICO',diagnostico:'K6'},'cambiar_estado',[200],{token:x.token});
    else if(r<0.80) {const sid=service(x,0);if(sid)item(x,sid,pick(x.d.products));}
    else get(x,'/api/services/','listar_ordenes');
    pause(2+Math.random()*3);
  } else if(c==='C04') {
    const r=Math.random();
    if(r<0.30) get(x,`/api/payments/service/${pick(x.d.services)}`,'saldo');
    else if(r<0.50) {const sid=c04Order(x);if(sid) payment(x,sid,20);}
    else if(r<0.70) {const sid=c04Order(x);if(sid) invoice(x,sid);}
    else if(r<0.90) pdf(x,pick(x.d.invoices));
    else get(x,'/api/invoices/','listar_comprobantes');
    pause(2+Math.random()*3);
  } else if(c==='R02' && name.startsWith('observacion_')) {
    read(x);pause(5);
  } else if(c==='E01'||c==='R01'||c==='R02') {
    mix(x,c==='R02');pause(2+Math.random()*3);
  } else if(c==='E02') {
    if(name==='observacion_final') {read(x);pause(5);}
    else {
      const parts=name.match(/^r(\d+)_b(\d+)_(?:check_)?([AB])$/);
      const d=x.d.race[`${parts[1]}_${parts[2]}`];
      if(name.includes('_check_')) {
        const product=(safeJson(get(x,'/api/products/','verificar_lote'))||[])
          .find(v=>v.id===d.product);
        const expected=10-Math.min(tenant==='A'?d.batch:5,10);
        if(Number(product?.stock)!==expected)
          integrity.add(1,tag(c,tenant,'stock_lote_incorrecto'));
      } else item(x,d.services[i],d.product,1,[200,400]);
    }
  } else if(c==='E03') {
    if(name==='observacion_final') {read(x);pause(5);}
    else {
      const parts=name.match(/^r(\d+)_(pay|inv|dup|check)_([AB])$/);
      const d=x.d.race[parts[1]];
      if(parts[2]==='pay') payment(x,d.payments[Math.floor(i/2)],80,[201,400]);
      if(parts[2]==='inv') invoiceRetry(x,d.invoices[i],`K6${fixture.run.slice(0,6)}`);
      if(parts[2]==='dup') invoice(x,d.invoices[i],`K6${fixture.run.slice(0,6)}`,[400]);
      if(parts[2]==='check') {
        const invoices=safeJson(get(x,'/api/invoices/','verificar_ronda'))||[];
        for(const sid of d.payments) {
          const result=safeJson(get(x,`/api/payments/service/${sid}`,'verificar_pago'));
          if(Number(result?.resumen?.total_pagado)!==80)
            integrity.add(1,tag(c,tenant,'pago_ronda_incorrecto'));
        }
        for(const sid of d.invoices)
          if(invoices.filter(v=>v.servicio_id===sid).length!==1)
            integrity.add(1,tag(c,tenant,'comprobante_ronda_incorrecto'));
      }
    }
  } else if(c==='E04') {
    if(name.startsWith('login_')) {
      if(Math.random()<1/7) globalLogin(c);
      else auth(c,tenant,pick(['admin','tecnico','vendedor']),true);
    }
    else read(x);
    pause(name.startsWith('login_')?0:2);
  } else if(c==='P01') {
    const pulse=Math.floor((Date.now()-exec.scenario.startTime-60000)/100000);
    if(pulse>=0 && pulse<6 && pulse!==lastP01Pulse) {
      if(Date.now()-sessions[tenant+'admin'].ts>1000) auth(c,tenant,'admin',true);
      lastP01Pulse=pulse;
    }
    read(x);pause(2);
  } else if(c==='P02') {
    read(x);pause(2);
  } else if(c==='P03') {
    const j=Math.floor(Math.random()*x.d.clients.length);
    const sid=service(x,100,x.d.clients[j],x.d.equipment[j]);
    if(sid)item(x,sid,pick(x.d.products));
    pause(5);
  } else if(c==='P04') {
    if(Math.random()<0.75) pdf(x,pick(x.d.invoices)); else image(x);
    pause(5);
  } else if(c==='R03') {
    if(name.startsWith('caducidad_')) {
      const sid=image(x,false);
      if(!sid) { integrity.add(1,tag(c,tenant,'sesion_no_creada'));return; }
      const foreign=context(c,tenant==='A'?'B':'A');
      const crossSession=req(c,foreign.tenant,'GET',
        `/api/uploads/session/${sid}`,null,'cruce_sesion_qr',[404],
        {token:foreign.token,tipo:'rechazo_esperado'});
      if(crossSession.status===200) leaks.add(1,tag(c,tenant,'cruce_sesion_qr'));
      sleep(11*60);
      req(c,tenant,'GET',`/api/uploads/session/${sid}`,null,
        'sesion_caducada',[404,410],{token:x.token,tipo:'rechazo_esperado'});
    } else if(name.startsWith('reuso_')) {
      const sid=image(x,true);
      if(!sid) { integrity.add(1,tag(c,tenant,'sesion_no_completada'));return; }
      const r=http.post(base+`/api/uploads/session/${sid}/upload`,
        {file:http.file(photo,'photo.jpg','image/jpeg')},
        {responseCallback:http.expectedStatuses(409),
          tags:{...tag(c,tenant,'reuso_qr'),tipo:'rechazo_esperado'}});
      ensure(r,[409],'reuso_qr',c,tenant);
    } else if(name==='observacion') { read(x);pause(5); }
    else image(x,Math.random()<0.60);
  } else if(c==='R04') {
    if(name==='lecturas') {read(x);pause(2);}
    else if(name==='orden') service(x,100);
    else if(name==='pago') {
      const sid=x.d.reserved.payment_orders[Math.floor(i/2)];
      if(sid) payment(x,sid,20);
      else integrity.add(1,tag(c,tenant,'fixture_pagos_agotado'));
    }
    else if(name==='comprobante') {
      const sid=x.d.reserved.invoice_orders[Math.floor(i/2)];
      if(sid){const inv=id(invoice(x,sid));if(inv)pdf(x,inv);}
      else integrity.add(1,tag(c,tenant,'fixture_comprobantes_agotado'));
    }
    else if(name==='licencia') license(x,pick(x.d.clients),null);
    else if(name==='foto') image(x);
  }
}

export function teardownFor(data) {
  lifecycle='verificacion';
  const c=data.caseId;
  if(c==='E02') {
    for(const tenant of ['A','B']) {
      const x=context(c,tenant);
      const products=safeJson(get(x,'/api/products/','verificar_stock'))||[];
      for(const d of Object.values(x.d.race)) {
        const p=products.find(v=>v.id===d.product);
        if(!p || p.stock!==Math.max(0,10-Math.min(tenant==='A'?d.batch:5,10)))
          integrity.add(1,tag(c,tenant,'stock_final'));
      }
    }
  }
  if(c==='E03') for(const tenant of ['A','B']) {
    const x=context(c,tenant);
    const invoices=safeJson(get(x,'/api/invoices/','verificar_comprobantes'))||[];
    for(const d of Object.values(x.d.race)) {
      for(const sid of d.payments) {
        const r=safeJson(get(x,`/api/payments/service/${sid}`,'verificar_saldo'));
        if(Number(r?.resumen?.total_pagado)!==80)
          integrity.add(1,tag(c,tenant,'pago_concurrente_incorrecto'));
      }
      for(const sid of d.invoices) if(invoices.filter(v=>v.servicio_id===sid).length!==1)
        integrity.add(1,tag(c,tenant,'cantidad_comprobantes'));
    }
  }
}
