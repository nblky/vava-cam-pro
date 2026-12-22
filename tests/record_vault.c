#include "record_vault.h"
#include "myvava.h"
#undef NDEBUG
#include <assert.h>
#include <fcntl.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>
static const char *token="0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef";
static const char *other="1123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef";
int main(void){
    char dir[]="/tmp/vava-vault-XXXXXX";assert(mkdtemp(dir));struct record_vault *v=record_vault_open(dir);assert(v&&!record_vault_configured(v));
    char stale[256];snprintf(stale,sizeof(stale),"%s/record-vault.tmp",dir);int stale_fd=open(stale,O_CREAT|O_EXCL|O_WRONLY,0600);assert(stale_fd>=0);close(stale_fd);
    assert(record_vault_setup(v,"short")==400);assert(record_vault_setup(v,"a long test password")==200);assert(record_vault_setup(v,"overwrite forbidden")==409);unlink(stale);
    char path[256];snprintf(path,sizeof(path),"%s/video",dir);int fd=open(path,O_CREAT|O_RDWR|O_EXCL,0600);assert(fd>=0);
    size_t size=3*65536+517;unsigned char *plain=malloc(size),out[65536];assert(plain);for(size_t i=0;i<size;i++)plain[i]=(unsigned char)(i*37);
    struct vault_writer *w=record_vault_writer(v,fd,true);assert(w);assert(record_vault_write(w,plain,137));assert(record_vault_write(w,plain+137,size-137));uint64_t bytes=0;assert(record_vault_finish(w,&bytes)&&bytes==size);
    assert(!record_vault_reader(v,token,fd,true,bytes));assert(record_vault_unlock(v,token,"wrong but long password")==403);
    /* Restart loses all unlocked keys, but the public key can still seal new files. */
    record_vault_close(v);v=record_vault_open(dir);assert(v&&record_vault_configured(v)&&!record_vault_unlocked(v,token));assert(record_vault_unlock(v,token,"a long test password")==200);assert(!record_vault_unlocked(v,other));
    struct vault_reader *r=record_vault_reader(v,token,fd,true,bytes);assert(r);for(size_t at=0;at<size;at+=317){size_t n=size-at;if(n>sizeof(out))n=sizeof(out);assert(record_vault_read(r,at,out,n)==(int)n&&!memcmp(out,plain+at,n));}record_vault_reader_close(r);
    unsigned char original;assert(pread(fd,&original,1,512+13)==1);unsigned char changed=original^1;assert(pwrite(fd,&changed,1,512+13)==1);r=record_vault_reader(v,token,fd,true,bytes);assert(r&&record_vault_read(r,0,out,32)==-1);record_vault_reader_close(r);assert(pwrite(fd,&original,1,512+13)==1);
    assert(!record_vault_reader(v,token,fd,true,bytes-65536));struct stat st;assert(!fstat(fd,&st));assert(!ftruncate(fd,st.st_size-1));assert(!record_vault_reader(v,token,fd,true,bytes));assert(!ftruncate(fd,st.st_size));
    record_vault_lock_all(v);assert(!record_vault_unlocked(v,token));record_vault_close(v);close(fd);free(plain);unlink(path);snprintf(path,sizeof(path),"%s/record-vault.pem",dir);unlink(path);rmdir(dir);puts("password isolation, restart sealing, random reads and tamper detection passed");return 0;
}
