"""Bounded REPO-INDEX-002 diagnostics. Invoke from the pinned engineering checkout."""
import os, json, hashlib, sys, stat
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
sys.path.insert(0,str(Path.cwd() / 'tools' / 'repository-pack-lab'))
import v1_first as f
from v1_scale import require, fingerprint, metadata, command
from v1_first_oracle import predict
BASE='b0650bb0a6442ec3ee7d8c1135a4a720939c9ffc'
PREVIOUS=Path('docs/research/results/data/REPO-INDEX-002-20261231-001/results.json')
old=json.loads(PREVIOUS.read_bytes())
layouts=[f.original('100M'),old['stages']['100M-1048576']['inventory']]
indices={'64':[0,1,1,0], '1000':[1,0,0,1]}
serials={'preflight':'011','64':'012','1000':'013'}
driver=Path(__file__).resolve().parent
root=Path(sys.argv[1])
out=Path(sys.argv[2])
mode=sys.argv[3]
def store(path,value):
    with path.open('x') as stream:
        json.dump(value,stream,indent=2)
        stream.write('\n')
def now():
    return datetime.now(timezone.utc).isoformat()
def sha(p):
    return hashlib.sha256(p).hexdigest()
pins={name:fingerprint(driver/name) for name in ['README.md','check.py']}
require(command('git','rev-parse','HEAD')==BASE and not command('git','status','--porcelain'),'exact checkout')
require(fingerprint(f.REFERENCE)==f.REFERENCE_PIN and len(layouts)==2,'REPO-INDEX-006 input')
def tag():
    rec=metadata('REPO-INDEX-002',serials[mode],[145],f.files())
    rec.update(diagnosticPins=pins, sequence=serials[mode],originalResults=fingerprint(PREVIOUS),
               cpuSet=sorted(os.sched_getaffinity(0)),heap=os.environ['DOTNET_GCHeapHardLimit'],
               raw=mode+'.json')
    require(rec['heap']=='30000000' and rec['cpuSet']==[3,4] and os.environ['DOTNET_PROCESSOR_COUNT']=='2','controls')
    rec['argv']=['check.py','<tmpfs>','<out>',mode]
    return rec
def catalog(i):
    inv=layouts[i]
    path,parent,rows=f.catalog(root,inv['catalog'])
    require(parent==(bytes.fromhex(layouts[0]['catalog']) if i else None),'parent')
    expected=f.audited_catalog('100M',i,inv)
    require(len(expected)==len(rows) and all(e==f.Entry(1,2,r.keys,0,r.packs,r.first,r.last,e.digest)
            for e,r in zip(rows,expected,strict=True)), 'rank geometry')
    return path,rows
def certify():
    data=tag()
    totals=[]
    for i,inv in enumerate(layouts):
        path,rows=catalog(i)
        count=0
        for row in rows:
            p=root/(row.digest.hex()+'.gix')
            info=p.lstat()
            require(info.st_size==row.size and stat.S_ISREG(info.st_mode),'size/type')
            with p.open('rb') as stream:
                raw=stream.read(row.size)
                require(len(raw)==row.size and stream.read(1)==b'' and
                        sha(memoryview(raw)[:-32])==row.digest.hex() and raw[-32:]==row.digest,'physical digest')
            del raw
            count+=row.size
        require(count==inv['bytes'],'aggregate')
        totals.append(dict(catalog=path.stem,segments=len(rows),byteSum=count))
        print(i,totals[-1],flush=True)
    data.update(verified=totals, finishedUtc=now())
    store(out/'preflight.json',data)
def validate_case(w,i,name,pin):
    inv=layouts[i]
    entries=f.audited_catalog('100M',i,inv)
    f.check_read(w,'100M',name,(inv,entries))
    require(w['repositorySha256']==pin,'assembly')
def execute():
    verified=json.loads((out/'preflight.json').read_bytes())
    rec=tag()
    for k in ('diagnosticPins','definitionSha256','binariesSha256','cpuSet','heap','originalResults'):
        require(rec[k]==verified[k],k)
    rows=[]
    keys=f.workload('100M',mode)[0]
    with TemporaryDirectory() as work:
        query=Path(work)/'keys.bin'
        query.write_bytes(keys)
        for index,i in enumerate(indices[mode]):
            path,_=catalog(i)
            live=predict(path,2,f.query_keys(keys))
            start=now()
            w=f.worker(f.DLL,'index-first',root,path.stem,query)
            row=dict(index=index,layout=i,startedUtc=start,finishedUtc=now(),worker=w)
            store(out/(mode+'-'+str(index)+'.json'),row)
            validate_case(w,i,mode,rec['binariesSha256'][f.ASSEMBLY])
            require(all(w[k]==v for k,v in live.items()),'file counts')
            print(index,i,w['hits'],w['opens'],w['bytes'],w['batch']['ms'],f.peak(w),flush=True)
            rows.append(row)
    rec.update(cases=rows,finishedUtc=now())
    store(out/(mode+'.json'),rec)
def audit():
    for name in serials:
        rec=json.loads((out/(name+'.json')).read_bytes())
        definition={p:fingerprint(f.BIN.parents[2]/p) for p in sorted(f.files())}
        require(rec['commit']==BASE and not rec['dirty'] and rec['diagnosticPins']==pins and
                rec['sourceSha256']==definition and rec['definitionSha256']==sha(json.dumps(definition,sort_keys=True).encode()) and
                rec['originalResults']==fingerprint(PREVIOUS) and rec['sequence']==serials[name] and
                rec['runId']=='REPO-INDEX-002/RUN-'+rec['startedUtc'][:10].replace('-','')+'-'+serials[name]+'-'+BASE[:7]+'-linux-x64','metadata')
        if name=='preflight':
            require(rec['verified']==[dict(catalog=i['catalog'],segments=i['segments'],byteSum=i['bytes']) for i in layouts],'input set')
            binaries=rec['binariesSha256']
            continue
        require(binaries==rec['binariesSha256'],'inconsistent build')
        for index,(row,i) in enumerate(zip(rec['cases'],indices[name],strict=True)):
            require((row['index'],row['layout'])==(index,i) and row==json.loads((out/(name+'-'+str(index)+'.json')).read_bytes()),'order')
            validate_case(row['worker'],i,name,binaries[f.ASSEMBLY])
        for pair in (0,2):
            a,b=[row['worker'] for row in sorted(rec['cases'][pair:pair+2],key=lambda r:r['layout'])]
            ms=lambda w: w['open']['ms']+w['batch']['ms']
            require(a['keys']==b['keys'] and a['digest']==b['digest'],'disagreeing answers')
            print(name,pair//2,'image ratio',round(a['bytes']/b['bytes'],3),'ms',round(ms(a),3),round(ms(b),3),
                  'ratio',round(ms(a)/ms(b),3),'rule',a['bytes']>=2*b['bytes'] and ms(a)>=2*ms(b))
if mode=='preflight': certify()
elif mode in indices: execute()
elif mode=='audit': audit()
else: raise ValueError('mode')
