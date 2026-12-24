import gzip, pathlib, stat
root=pathlib.Path('stage')
with open('debian12-wifi-power.cpio.gz','wb') as file, gzip.GzipFile(filename='',mode='wb',fileobj=file,mtime=0) as out:
    def emit(i,name,mode,data=b'',major=0,minor=0):
        name=name.encode()+b'\0'
        values=(i, mode,0,0,1,0,len(data),0,0,major,minor,len(name),0)
        head=b'070701'+''.join(f'{x:08x}' for x in values).encode()+name
        out.write(head+b'\0'*(-len(head)%4)+data+b'\0'*(-len(data)%4))
    for i,p in enumerate(sorted(root.rglob('*')),1):
        mode=p.lstat().st_mode
        data=p.readlink().as_posix().encode() if p.is_symlink() else (p.read_bytes() if p.is_file() else b'')
        emit(i,p.relative_to(root).as_posix(),mode,data)
    emit(10000,'dev/console',stat.S_IFCHR|0o600,major=5,minor=1)
    emit(10001,'TRAILER!!!',0)
