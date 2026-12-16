"""Narrow read-only ext4 extractor for the accepted 16 MiB fixtures only.

Not a general ext4 implementation, metadata checksum verifier or fsck.
No mounting, repair or filesystem replay. Unsupported layout fails closed.
"""
import struct

B=4096
SIZE=16*1024*1024


def need(ok,msg):
    if not ok:
        raise AssertionError(msg)


def u16(b,o):
    return struct.unpack_from("<H",b,o)[0]


def u32(b,o):
    return struct.unpack_from("<I",b,o)[0]


class Image:
    def __init__(self,data):
        self.data=data
        s=data[1024:2048]
        need(len(data)==SIZE and u16(s,56)==0xef53 and u16(s,58)==1 and
             (u32(s,4),u32(s,20),u32(s,24),u32(s,32),u32(s,40),u32(s,0),u16(s,88),u16(s,254))==
             (4096,0,2,32768,4096,4096,256,64),"locked ext4 geometry")
        need((u32(s,92),u32(s,96),u32(s,100))==(0x3c,0x2c2,0x46b),"locked ext4 features")
        g=data[B:B+64]
        self.bb,self.ib,self.it=struct.unpack_from("<III",g)
        need(all(1<x<4096 for x in (self.bb,self.ib,self.it)) and
             self.it+256<=4096 and not any(g[32:44]) and self.bb!=self.ib and
             not self.it<=self.bb<self.it+256 and not self.it<=self.ib<self.it+256,"group geometry")
        self.used=set()

    def allocated(self,bitmap,index):
        return bool(self.data[bitmap*B+index//8] & (1<<(index%8)))

    def inode(self,n,kind):
        need(0<n<=4096 and self.allocated(self.ib,n-1),"inode allocation")
        i=self.data[self.it*B+(n-1)*256:self.it*B+n*256]
        mode,size,flags=u16(i,0),u32(i,4),u32(i,32)
        need(mode&0xf000==kind and u16(i,26)>0 and u32(i,108)==0 and u32(i,20)==0
             and flags==0x80000,"inode type/flags")
        need(0<size<=9*B and (kind!=0x8000 or u16(i,26)==1),"inode size/link count")
        e=i[40:100]
        magic,num,cap,depth=struct.unpack_from("<HHHH",e)
        need(magic==0xf30a and 0<num<=cap==4 and depth==0,"extent root")
        blocks=[]
        for k in range(num):
            logical,length,high,physical=struct.unpack_from("<IHHI",e,12+k*12)
            need(logical==len(blocks) and 0<length<=9 and high==0 and
                 1<physical and physical+length<=4096,"extent geometry")
            for b in range(physical,physical+length):
                need(b not in self.used and self.allocated(self.bb,b) and b not in (self.bb,self.ib)
                     and not self.it<=b<self.it+256,"extent allocation/overlap")
                self.used.add(b)
                blocks.append(b)
        need(len(blocks)==(size+B-1)//B,"extent length")
        return b"".join(self.data[b*B:(b+1)*B] for b in blocks)[:size],blocks

    def directory(self,n):
        data,_=self.inode(n,0x4000)
        need(len(data)%B==0,"directory size")
        entries={}
        for base in range(0,len(data),B):
            pos=base
            while pos<base+B:
                need(pos+8<=base+B,"directory header")
                ino,reclen,nlen,kind=struct.unpack_from("<IHBB",data,pos)
                need(reclen>=8 and reclen%4==0 and pos+reclen<=base+B and nlen<=reclen-8,
                     "directory entry")
                if ino:
                    name=data[pos+8:pos+8+nlen].decode("ascii")
                    need(name and "/" not in name and name not in entries and kind in (1,2),
                         "directory name/type")
                    entries[name]=(ino,kind)
                pos+=reclen
        return entries

    def files(self):
        root=self.directory(2)
        need(set(root)=={".","..","lost+found","private"} and root["private"][1]==2 and
             root["."]==root[".."]==(2,2),"root namespace")
        p=root["private"][0]
        d=self.directory(p)
        need(d.get(".")==(p,2) and d.get("..")==(2,2) and set(d)-{".",".."} in
             ({"resource.db"},{"resource.db","resource.db-journal"}),"private namespace")
        out,maps={},{}
        for name,(ino,kind) in d.items():
            if name in (".",".."):
                continue
            need(kind==1,"regular dirent")
            out[name],maps[name]=self.inode(ino,0x8000)
        return out,maps
