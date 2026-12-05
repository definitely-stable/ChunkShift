"""Bounded etcd v3 JSON-gateway witness experiment. No production trust grant."""
import base64
from dataclasses import asdict, dataclass
import http.client
import json
import re
import signal
import ssl

from checkpoint_provider import parse, shape, wire
from durable_trust import Witness
from intent_model import InvalidIntent
from recovery_proposal import require

LIMIT=65536
KEY=re.compile(r"/chunkshift-lab/[0-9a-f]{32}/[0-5]/(?:main|race)")
PATHS=("/v3/kv/range","/v3/kv/txn")


def b64(raw):
    return base64.b64encode(raw).decode("ascii")


def unb64(value):
    require(type(value) is str and len(value)<=4096,"invalid gateway base64 extent")
    try:
        raw=base64.b64decode(value,validate=True)
    except ValueError as exc:
        raise InvalidIntent("invalid gateway base64") from exc
    require(b64(raw)==value,"noncanonical gateway base64")
    return raw


def unique(pairs):
    result={}
    for k,v in pairs:
        require(k not in result,"duplicate gateway field")
        result[k]=v
    return result


def decode(raw):
    require(type(raw) is bytes and 0<len(raw)<=LIMIT,"invalid gateway response extent")
    try:
        value=json.loads(raw.decode("utf-8"),object_pairs_hook=unique)
    except (ValueError,UnicodeError,RecursionError) as exc:
        raise InvalidIntent("invalid gateway response") from exc
    require(type(value) is dict,"invalid gateway response type")
    return value


def integer(value, *, maximum=(1<<63)-1):
    require(type(value) is str and re.fullmatch(r"[1-9][0-9]{0,19}",value) is not None
            and int(value)<=maximum,"invalid gateway integer")
    return int(value)


def header(value,cluster=None):
    require(type(value) is dict and {"cluster_id","member_id","revision","raft_term"}<=set(value),
            "missing gateway header")
    ident=integer(value["cluster_id"],maximum=(1<<64)-1)
    integer(value["member_id"],maximum=(1<<64)-1)
    revision=integer(value["revision"])
    integer(value["raft_term"],maximum=(1<<64)-1)
    require(cluster is None or ident==cluster,"wrong pinned cluster")
    return ident,revision


def seal(value):
    require(type(value) is Witness,"invalid witness seal")
    return b64(wire(asdict(value)))


def decode_seal(value):
    fields=parse(unb64(value))
    shape(fields,("domain","generation","commitment"))
    return Witness(**fields)


@dataclass(frozen=True)
class Snapshot:
    key: str
    witness: Witness
    revision: int
    created: int
    version: int


class Channel:
    """Single request per connection. No redirects, retries, proxies or secrets in evidence."""
    def __init__(self,port,context,events):
        require(type(port) is int and 0<port<65536 and
                isinstance(context,ssl.SSLContext) and context.verify_mode==ssl.CERT_REQUIRED
                and context.check_hostname,"invalid TLS channel")
        self.port=port
        self.context=context
        self.events=events

    def request(self,path,body):
        require(path in PATHS,"unexpected gateway route")
        raw=wire(body)
        require(len(raw)<=8192,"gateway request too large")
        row=dict(path=path,request=body,response=None,status=None)
        conn=http.client.HTTPSConnection("127.0.0.1",self.port,context=self.context,timeout=10)
        try:
            conn.request("POST",path,body=raw,headers={"Content-Type":"application/json"})
            response=conn.getresponse()
            row["status"]=response.status
            data=response.read(LIMIT+1)
            require(len(data)<=LIMIT,"oversized gateway response")
            row["response"]=data.decode("utf-8")
            require(response.status==200,"gateway rejected request")
            return decode(data)
        except (OSError,http.client.HTTPException,UnicodeError) as exc:
            row["error"]=type(exc).__name__
            raise InvalidIntent("gateway transport unavailable") from exc
        finally:
            conn.close()
            self.events.append(row)


class Client:
    def __init__(self,channel,cluster):
        require(type(cluster) is int and 0<cluster<1<<64,"missing owner-pinned cluster")
        self.channel=channel
        self.cluster=cluster

    def read(self,key):
        require(type(key) is str and KEY.fullmatch(key) is not None,"invalid witness key")
        encoded=b64(key.encode("ascii"))
        # No historical revision, range_end, serializable or cached fallback.
        reply=self.channel.request("/v3/kv/range",dict(key=encoded,serializable=False))
        require(set(reply)<={"header","kvs","count","more"},"unexpected range fields")
        _,rev=header(reply.get("header"),self.cluster)
        require(reply.get("more",False) is False,"partial range")
        items=reply.get("kvs",[])
        require(type(items) is list and len(items)<=1,"wrong key cardinality")
        if not items:
            require(reply.get("count","0")=="0","wrong empty range count")
            return None
        require(reply.get("count")=="1","wrong range count")
        kv=items[0]
        require(type(kv) is dict and set(kv)<={"key","value","create_revision","mod_revision","version","lease"}
                and kv.get("key")==encoded and kv.get("lease","0")=="0","wrong key or leased witness")
        created=integer(kv.get("create_revision"))
        modified=integer(kv.get("mod_revision"))
        version=integer(kv.get("version"))
        require(created<=modified<=rev,"invalid witness revision order")
        return Snapshot(key,decode_seal(kv.get("value")),modified,created,version)

    def cas(self,expected,next_witness):
        require(type(expected) is Snapshot and KEY.fullmatch(expected.key) is not None and
                type(next_witness) is Witness and next_witness.domain==expected.witness.domain and
                next_witness.generation==expected.witness.generation+1,"invalid proposed witness CAS")
        key=b64(expected.key.encode("ascii"))
        # Both exact current bytes AND store revision. A stale revision must
        # fail even if bytes are unchanged. No put on failure.
        request=dict(compare=[dict(key=key,target="MOD",result="EQUAL",
                                   mod_revision=str(expected.revision)),
                              dict(key=key,target="VALUE",result="EQUAL",value=seal(expected.witness))],
                     success=[dict(request_put=dict(key=key,value=seal(next_witness)))],failure=[])
        return transaction(self.channel,self.cluster,request)


def transaction(channel,cluster,request):
    reply=channel.request("/v3/kv/txn",request)
    require(set(reply)<={"header","succeeded","responses"},"unexpected transaction response")
    _,revision=header(reply.get("header"),cluster)
    success=reply.get("succeeded",False)
    require(type(success) is bool,"invalid transaction result")
    responses=reply.get("responses",[])
    require(type(responses) is list and len(responses)==int(success),"wrong transaction effect count")
    if success:
        shape(responses[0],("response_put",))
        put=responses[0]["response_put"]
        require(type(put) is dict and set(put)=={"header"} and
                put["header"].get("revision")==str(revision),"put revision mismatch")
    return success


def bootstrap(channel,cluster,key,witness):
    """Supervisor-only independent genesis, never called by read or CAS."""
    require(KEY.fullmatch(key) is not None and witness.generation==1,"invalid genesis")
    key=b64(key.encode("ascii"))
    return transaction(channel,cluster,dict(compare=[dict(key=key,target="VERSION",
                    result="EQUAL",version="0")],success=[dict(request_put=dict(
                    key=key,value=seal(witness)))],failure=[]))


def verify_shutdown(raw, code, data_dir):
    """Pinned etcd Unix SIGTERM contract, not arbitrary nonzero exit acceptance.

    v3.6.17 pkg/osutil/interrupt_unix.go invokes registered close handlers,
    restores the default handler and sends the received signal to itself.
    Verify the exact signal AND completed ordered server-close log markers.
    The CI controller is the owner of the subprocess and its log.
    """
    require(type(code) is int and code == -signal.SIGTERM,
            "unexpected orderly etcd exit: "+str(code))
    require(type(raw) is bytes and 0<len(raw)<=4*1024*1024,
            "invalid shutdown log extent")
    try:
        rows=[json.loads(line,object_pairs_hook=unique) for line in raw.splitlines()]
    except (ValueError,UnicodeError,RecursionError) as exc:
        raise InvalidIntent("invalid shutdown log") from exc
    require(all(type(row) is dict and type(row.get("msg")) is str and
                row.get("level") not in ("panic","fatal","dpanic") for row in rows),
            "invalid or fatal etcd log")
    wanted=("received signal; shutting down","closing etcd server","closed etcd server")
    markers=[row for row in rows if row["msg"] in wanted]
    require(tuple(row["msg"] for row in markers)==wanted and
            markers[0].get("signal")=="terminated" and
            all(row.get("name")=="witness" and row.get("data-dir")==data_dir
                for row in markers[1:]) and rows[-1]==markers[-1],
            "etcd shutdown markers missing, reordered or foreign")
    return dict(signal="SIGTERM",close_started=True,close_completed=True)
