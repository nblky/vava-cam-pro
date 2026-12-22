#include "external_copy.h"
#include <fcntl.h>
#include <errno.h>
#include <openssl/crypto.h>
#include <openssl/evp.h>
#include <pthread.h>
#include <poll.h>
#include <sqlite3.h>
#include <stdatomic.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <strings.h>
#include <sys/stat.h>
#include <time.h>
#include <unistd.h>
#if VAVA_EXTERNAL_CURL
#include <curl/curl.h>
#endif
struct external_copy {pthread_mutex_t lock;pthread_t thread;bool started;atomic_bool stopping;sqlite3 *db;struct {char device[64];unsigned revision;uint64_t cloud,nvr;} scans[64];struct file_store *files;struct nvr_store *nvr;};
struct target {char device[64],url[512],token[129];unsigned revision;bool cloud,nvr;uint64_t since;};
static sqlite3_stmt *query(struct external_copy *s,const char *sql){sqlite3_stmt *q=NULL;return sqlite3_prepare_v2(s->db,sql,-1,&q,NULL)==SQLITE_OK?q:NULL;}
static void bind_text(sqlite3_stmt *q,int i,const char *s){sqlite3_bind_text(q,i,s,-1,SQLITE_TRANSIENT);}
static bool target(struct external_copy *s,const char *device,struct target *t){
    sqlite3_stmt *q=query(s,"SELECT revision,url,token,cloud,nvr,since FROM targets WHERE device=?1");if(!q)return false;bind_text(q,1,device);int step=sqlite3_step(q);memset(t,0,sizeof(*t));snprintf(t->device,sizeof(t->device),"%s",device);if(step==SQLITE_ROW){t->revision=(unsigned)sqlite3_column_int64(q,0);snprintf(t->url,sizeof(t->url),"%s",sqlite3_column_text(q,1));snprintf(t->token,sizeof(t->token),"%s",sqlite3_column_text(q,2));t->cloud=sqlite3_column_int(q,3);t->nvr=sqlite3_column_int(q,4);t->since=(uint64_t)sqlite3_column_int64(q,5);}sqlite3_finalize(q);return step==SQLITE_ROW||step==SQLITE_DONE;
}
static bool valid_url(const char *url){
    if(!url||strlen(url)>450||strncmp(url,"https://",8)||!url[8])return false;
    for(const char *p=url;*p;++p)if(!((*p>='a'&&*p<='z')||(*p>='A'&&*p<='Z')||(*p>='0'&&*p<='9')||strchr(":/.-_~[]",*p)))return false;
    return !strstr(url+8,"..")&&url[strlen(url)-1]!='/';
}
bool external_copy_available(void){
#if VAVA_EXTERNAL_CURL
    return true;
#else
    return false;
#endif
}
int external_copy_configure(struct external_copy *s,const char *device,unsigned revision,const char *url,const char *token,bool cloud,bool nvr){
    if(!s||!myvava_id_valid(device)||!url||!token||strlen(token)>128||revision==UINT32_MAX||((cloud||nvr)&&!valid_url(url))||(*url&&!valid_url(url)))return 400;
    for(const unsigned char *p=(const unsigned char *)token;*p;++p)if(*p<33||*p>126)return 400;if((cloud||nvr)&&!external_copy_available())return 501;
    pthread_mutex_lock(&s->lock);struct target old;int code=503;if(!target(s,device,&old))goto done;if(old.revision!=revision){code=409;goto done;}
    /* Saving an unchanged form must not cancel retries or move the cutoff for
     * new files. An empty submitted token means retaining the stored token. */
    if(!strcmp(old.url,url)&&old.cloud==cloud&&old.nvr==nvr&&(!*token||!strcmp(old.token,token))){code=200;goto done;}
    /* A new revision never silently redirects a pending upload to a new host. */
    if(sqlite3_exec(s->db,"BEGIN IMMEDIATE",NULL,NULL,NULL)!=SQLITE_OK)goto done;sqlite3_stmt *q=query(s,"INSERT INTO targets VALUES(?1,?2,?3,?4,?5,?6,?7) ON CONFLICT(device) DO UPDATE SET revision=excluded.revision,url=excluded.url,token=excluded.token,cloud=excluded.cloud,nvr=excluded.nvr,since=excluded.since");bool ok=q!=NULL;
    if(q){bind_text(q,1,device);sqlite3_bind_int64(q,2,revision+1);bind_text(q,3,url);bind_text(q,4,*token?token:old.token);sqlite3_bind_int(q,5,cloud);sqlite3_bind_int(q,6,nvr);sqlite3_bind_int64(q,7,(sqlite3_int64)time(NULL));ok=sqlite3_step(q)==SQLITE_DONE;sqlite3_finalize(q);}
    q=ok?query(s,"UPDATE jobs SET state='destination_changed' WHERE device=?1 AND state IN ('queued','uploading','retry_wait')"):NULL;if(q){bind_text(q,1,device);ok=sqlite3_step(q)==SQLITE_DONE;sqlite3_finalize(q);}else ok=false;
    if(ok)ok=sqlite3_exec(s->db,"COMMIT",NULL,NULL,NULL)==SQLITE_OK;if(!ok)sqlite3_exec(s->db,"ROLLBACK",NULL,NULL,NULL);code=ok?200:503;
done:OPENSSL_cleanse(&old,sizeof(old));pthread_mutex_unlock(&s->lock);return code;
}
bool external_copy_status(struct external_copy *s,const char *device,char *out,size_t cap){
    if(!s)return false;pthread_mutex_lock(&s->lock);struct target t;bool ok=target(s,device,&t);int n=ok?snprintf(out,cap,"{\"ok\":true,\"available\":%s,\"revision\":%u,\"url\":\"%s\",\"token_set\":%s,\"cloud\":%s,\"nvr\":%s,\"local_originals_retained\":true,\"jobs\":[",external_copy_available()?"true":"false",t.revision,t.url,*t.token?"true":"false",t.cloud?"true":"false",t.nvr?"true":"false"):-1;size_t used=n>0?(size_t)n:cap;ok=ok&&used<cap;sqlite3_stmt *q=ok?query(s,"SELECT kind,id,revision,state,attempts,error FROM jobs WHERE device=?1 ORDER BY rowid DESC LIMIT 32"):NULL;if(!q)ok=false;unsigned count=0;int step=SQLITE_DONE;
    if(q){bind_text(q,1,device);while(ok&&(step=sqlite3_step(q))==SQLITE_ROW){n=snprintf(out+used,cap-used,"%s{\"source\":\"%s\",\"id\":\"%016llx\",\"revision\":%lld,\"state\":\"%s\",\"attempts\":%d,\"error\":\"%s\"}",count++?",":"",sqlite3_column_text(q,0),(unsigned long long)sqlite3_column_int64(q,1),(long long)sqlite3_column_int64(q,2),sqlite3_column_text(q,3),sqlite3_column_int(q,4),sqlite3_column_text(q,5));if(n<=0||(size_t)n>=cap-used)ok=false;else used+=(size_t)n;}sqlite3_finalize(q);}if(ok&&step==SQLITE_DONE&&used+3<cap)memcpy(out+used,"]}",3);else ok=false;OPENSSL_cleanse(&t,sizeof(t));pthread_mutex_unlock(&s->lock);return ok;
}
#if VAVA_EXTERNAL_CURL
struct transfer {struct external_copy *store;const struct target *target;int fd;const char *memory;uint64_t size,offset;char received[65];bool receipt_seen,receipt_invalid,headers_complete;};
static size_t read_body(char *out,size_t size,size_t count,void *arg){struct transfer *t=arg;size_t n=size*count;if(n>t->size-t->offset)n=(size_t)(t->size-t->offset);if(!n)return 0;if(t->memory){memcpy(out,t->memory+t->offset,n);t->offset+=n;return n;}ssize_t k;do{k=pread(t->fd,out,n,(off_t)t->offset);}while(k<0&&errno==EINTR);if(k<0)return CURL_READFUNC_ABORT;t->offset+=(uint64_t)k;return (size_t)k;}
static size_t response_header(char *p,size_t size,size_t count,void *arg){
    struct transfer *t=arg;if(count&&size>SIZE_MAX/count)return 0;size_t n=size*count;
    /* libcurl also reports informational responses. Only the final response's
     * single, exact receipt can confirm the object; never reuse an earlier one. */
    if(n>=5&&!memcmp(p,"HTTP/",5)){t->received[0]=0;t->receipt_seen=t->receipt_invalid=t->headers_complete=false;return n;}
    if((n==2&&p[0]=='\r'&&p[1]=='\n')||(n==1&&p[0]=='\n')){t->headers_complete=true;return n;}
    static const char name[]="X-Content-SHA256:";
    if(n>=sizeof(name)-1&&!strncasecmp(p,name,sizeof(name)-1)){
        if(t->receipt_seen||t->headers_complete)t->receipt_invalid=true;
        t->receipt_seen=true;
        const char *v=p+sizeof(name)-1,*end=p+n;
        while(v<end&&(*v==' '||*v=='\t'))++v;
        while(end>v&&(end[-1]=='\r'||end[-1]=='\n'||end[-1]==' '||end[-1]=='\t'))--end;
        if(end-v!=64){t->receipt_invalid=true;return n;}
        for(unsigned i=0;i<64;++i){unsigned char c=(unsigned char)v[i];if(c>='A'&&c<='F')c=(unsigned char)(c-'A'+'a');if(!((c>='0'&&c<='9')||(c>='a'&&c<='f')))t->receipt_invalid=true;t->received[i]=(char)c;}
        t->received[64]=0;
    }else if(n&&(p[0]==' '||p[0]=='\t')&&t->receipt_seen&&!t->headers_complete)t->receipt_invalid=true;
    return n;
}
static size_t discard(char *p,size_t a,size_t b,void *arg){(void)p;(void)arg;return a*b;}
static int progress(void *arg,curl_off_t a,curl_off_t b,curl_off_t c,curl_off_t d){(void)a;(void)b;(void)c;(void)d;struct transfer *t=arg;if(atomic_load(&t->store->stopping))return 1;pthread_mutex_lock(&t->store->lock);struct target current;bool ok=target(t->store,t->target->device,&current)&&current.revision==t->target->revision;OPENSSL_cleanse(&current,sizeof(current));pthread_mutex_unlock(&t->store->lock);return !ok;}
static bool digest(int fd,const char *memory,uint64_t size,char sha[65]){EVP_MD_CTX *ctx=EVP_MD_CTX_new();bool ok=ctx&&EVP_DigestInit_ex(ctx,EVP_sha256(),NULL)==1;uint8_t data[65536],hash[32];uint64_t at=0;while(ok&&at<size){size_t n=size-at>sizeof(data)?sizeof(data):(size_t)(size-at);ssize_t k=memory?(memcpy(data,memory+at,n),(ssize_t)n):pread(fd,data,n,(off_t)at);if(k<0&&errno==EINTR)continue;if(k<=0){ok=false;break;}ok=EVP_DigestUpdate(ctx,data,(size_t)k)==1;at+=(uint64_t)k;}unsigned n=0;ok=ok&&EVP_DigestFinal_ex(ctx,hash,&n)==1&&n==32;if(ok)myvava_hex(hash,32,sha);EVP_MD_CTX_free(ctx);return ok;}
static bool put(struct external_copy *s,const struct target *t,const char *url,int fd,const char *memory,uint64_t size){
    char sha[65];if(!digest(fd,memory,size,sha))return false;CURL *c=curl_easy_init();if(!c)return false;struct transfer x={.store=s,.target=t,.fd=fd,.memory=memory,.size=size};struct curl_slist *headers=NULL;char header[200];snprintf(header,sizeof(header),"X-Content-SHA256: %s",sha);headers=curl_slist_append(headers,header);headers=curl_slist_append(headers,"Content-Type: application/octet-stream");headers=curl_slist_append(headers,"Expect:");if(*t->token){snprintf(header,sizeof(header),"Authorization: Bearer %s",t->token);headers=curl_slist_append(headers,header);OPENSSL_cleanse(header,sizeof(header));}
    curl_easy_setopt(c,CURLOPT_URL,url);curl_easy_setopt(c,CURLOPT_UPLOAD,1L);curl_easy_setopt(c,CURLOPT_PROTOCOLS_STR,"https");curl_easy_setopt(c,CURLOPT_FOLLOWLOCATION,0L);curl_easy_setopt(c,CURLOPT_PROXY,"");curl_easy_setopt(c,CURLOPT_SSL_VERIFYPEER,1L);curl_easy_setopt(c,CURLOPT_SSL_VERIFYHOST,2L);const char *ca=getenv("VAVA_UPLOAD_CA_FILE");if(ca&&*ca)curl_easy_setopt(c,CURLOPT_CAINFO,ca);curl_easy_setopt(c,CURLOPT_HTTPHEADER,headers);curl_easy_setopt(c,CURLOPT_INFILESIZE_LARGE,(curl_off_t)size);curl_easy_setopt(c,CURLOPT_READFUNCTION,read_body);curl_easy_setopt(c,CURLOPT_READDATA,&x);curl_easy_setopt(c,CURLOPT_HEADERFUNCTION,response_header);curl_easy_setopt(c,CURLOPT_HEADERDATA,&x);curl_easy_setopt(c,CURLOPT_WRITEFUNCTION,discard);curl_easy_setopt(c,CURLOPT_CONNECTTIMEOUT,5L);curl_easy_setopt(c,CURLOPT_TIMEOUT,120L);curl_easy_setopt(c,CURLOPT_LOW_SPEED_LIMIT,1024L);curl_easy_setopt(c,CURLOPT_LOW_SPEED_TIME,15L);curl_easy_setopt(c,CURLOPT_NOSIGNAL,1L);curl_easy_setopt(c,CURLOPT_NOPROGRESS,0L);curl_easy_setopt(c,CURLOPT_XFERINFOFUNCTION,progress);curl_easy_setopt(c,CURLOPT_XFERINFODATA,&x);CURLcode result=curl_easy_perform(c);long status=0;curl_easy_getinfo(c,CURLINFO_RESPONSE_CODE,&status);curl_slist_free_all(headers);curl_easy_cleanup(c);return result==CURLE_OK&&status>=200&&status<300&&x.offset==size&&x.headers_complete&&x.receipt_seen&&!x.receipt_invalid&&!strcmp(sha,x.received);
}
static void discover(struct external_copy *s,const struct target *t,const char *kind){
    unsigned index=0;for(;index<64;++index)if(!strcmp(s->scans[index].device,t->device)||!s->scans[index].device[0])break;if(index==64)return;if(s->scans[index].revision!=t->revision){memset(&s->scans[index],0,sizeof(s->scans[index]));strcpy(s->scans[index].device,t->device);s->scans[index].revision=t->revision;}uint64_t *cursor=!strcmp(kind,"cloud")?&s->scans[index].cloud:&s->scans[index].nvr;uint64_t after=*cursor,id=0;for(unsigned i=0;i<256&&!atomic_load(&s->stopping);++i){bool found;if(!strcmp(kind,"cloud")){struct myvava_file f;found=file_store_next_cloud(s->files,t->device,t->since,after,&f);if(found)id=f.id;}else found=nvr_store_next_object(s->nvr,t->device,t->since,after,&id);if(!found){*cursor=0;break;}after=id;*cursor=id;pthread_mutex_lock(&s->lock);sqlite3_stmt *q=query(s,"INSERT OR IGNORE INTO jobs(device,revision,kind,id,state,attempts,next,error) VALUES(?1,?2,?3,?4,'queued',0,0,'')");if(q){bind_text(q,1,t->device);sqlite3_bind_int(q,2,(int)t->revision);bind_text(q,3,kind);sqlite3_bind_int64(q,4,(sqlite3_int64)id);sqlite3_step(q);sqlite3_finalize(q);}pthread_mutex_unlock(&s->lock);}
}
static void upload_one(struct external_copy *s,const struct target *t){
    char kind[8]="";uint64_t id=0;unsigned attempts=0;pthread_mutex_lock(&s->lock);sqlite3_stmt *q=query(s,"SELECT kind,id,attempts FROM jobs WHERE device=?1 AND revision=?2 AND state IN ('queued','retry_wait') AND next<=?3 ORDER BY next,rowid LIMIT 1");if(q){bind_text(q,1,t->device);sqlite3_bind_int(q,2,(int)t->revision);sqlite3_bind_int64(q,3,(sqlite3_int64)time(NULL));if(sqlite3_step(q)==SQLITE_ROW){snprintf(kind,sizeof(kind),"%s",sqlite3_column_text(q,0));id=(uint64_t)sqlite3_column_int64(q,1);attempts=(unsigned)sqlite3_column_int(q,2)+1;}sqlite3_finalize(q);}pthread_mutex_unlock(&s->lock);if(!id)return;
    pthread_mutex_lock(&s->lock);q=query(s,"UPDATE jobs SET state='uploading' WHERE device=?1 AND revision=?2 AND kind=?3 AND id=?4 AND state IN ('queued','retry_wait')");if(q){bind_text(q,1,t->device);sqlite3_bind_int(q,2,(int)t->revision);bind_text(q,3,kind);sqlite3_bind_int64(q,4,(sqlite3_int64)id);sqlite3_step(q);sqlite3_finalize(q);}pthread_mutex_unlock(&s->lock);
    bool nvr=!strcmp(kind,"nvr");struct myvava_file f={0};int fd=-1;struct nvr_reader *r=NULL;char metadata[4096];if(nvr){r=nvr_store_acquire_object(s->nvr,t->device,id,&fd);if(r&&!nvr_store_info(s->nvr,t->device,id,metadata,sizeof(metadata))){nvr_store_release(r);r=NULL;fd=-1;}}else{fd=file_store_acquire(s->files,t->device,id,&f);char sha[65];myvava_hex(f.sha256,32,sha);snprintf(metadata,sizeof(metadata),"{\"format\":\"vava-event-native-v1\",\"device\":\"%s\",\"serial\":\"%s\",\"id\":\"%016llx\",\"bytes\":%u,\"encrypted\":%s,\"sha256\":\"%s\",\"unix_seconds\":%llu,\"file_type\":%u}",t->device,f.serial,(unsigned long long)id,f.size,file_store_encrypted(s->files)?"true":"false",sha,(unsigned long long)f.unix_seconds,f.file_type);}
    struct stat st;bool exists=fd>=0&&!fstat(fd,&st)&&S_ISREG(st.st_mode)&&st.st_size>0;bool ok=false;if(exists){char url[768];snprintf(url,sizeof(url),"%s/%s/%s/%016llx.blob",t->url,t->device,kind,(unsigned long long)id);ok=put(s,t,url,fd,NULL,(uint64_t)st.st_size);if(ok){snprintf(url,sizeof(url),"%s/%s/%s/%016llx.json",t->url,t->device,kind,(unsigned long long)id);ok=put(s,t,url,-1,metadata,strlen(metadata));}}if(r)nvr_store_release(r);else if(fd>=0)file_store_release(s->files,t->device,id,fd);
    pthread_mutex_lock(&s->lock);q=query(s,"UPDATE jobs SET state=?5,attempts=?6,next=?7,error=?8 WHERE device=?1 AND revision=?2 AND kind=?3 AND id=?4 AND state IN ('uploading','queued','retry_wait')");if(q){bind_text(q,1,t->device);sqlite3_bind_int(q,2,(int)t->revision);bind_text(q,3,kind);sqlite3_bind_int64(q,4,(sqlite3_int64)id);bind_text(q,5,ok?"committed":exists?"retry_wait":"source_expired");sqlite3_bind_int(q,6,(int)attempts);unsigned delay=attempts>8?300:1u<<attempts;sqlite3_bind_int64(q,7,(sqlite3_int64)time(NULL)+delay);bind_text(q,8,ok?"":exists?"remote_upload_or_digest_not_confirmed":"local_original_unavailable");sqlite3_step(q);sqlite3_finalize(q);}pthread_mutex_unlock(&s->lock);
}
static void *worker(void *arg){struct external_copy *s=arg;while(!atomic_load(&s->stopping)){char devices[64][64];unsigned count=0;pthread_mutex_lock(&s->lock);sqlite3_stmt *q=query(s,"SELECT device FROM targets WHERE cloud=1 OR nvr=1 LIMIT 64");if(q){while(count<64&&sqlite3_step(q)==SQLITE_ROW)snprintf(devices[count++],64,"%s",sqlite3_column_text(q,0));sqlite3_finalize(q);}pthread_mutex_unlock(&s->lock);for(unsigned i=0;i<count&&!atomic_load(&s->stopping);++i){struct target t;pthread_mutex_lock(&s->lock);bool ok=target(s,devices[i],&t);pthread_mutex_unlock(&s->lock);if(ok){if(t.cloud)discover(s,&t,"cloud");if(t.nvr)discover(s,&t,"nvr");upload_one(s,&t);}OPENSSL_cleanse(&t,sizeof(t));}for(unsigned i=0;i<10&&!atomic_load(&s->stopping);++i)poll(NULL,0,100);}return NULL;}
#endif
struct external_copy *external_copy_open(const char *state,struct file_store *files,struct nvr_store *nvr){
    struct external_copy *s=calloc(1,sizeof(*s));if(!s)return NULL;pthread_mutex_init(&s->lock,NULL);s->files=files;s->nvr=nvr;char path[4096];if(snprintf(path,sizeof(path),"%s/external-copy.sqlite3",state)>=(int)sizeof(path))goto fail;int fd=open(path,O_RDWR|O_CREAT|O_NOFOLLOW|O_CLOEXEC,0600);if(fd<0)goto fail;struct stat st;bool safe=!fstat(fd,&st)&&S_ISREG(st.st_mode)&&st.st_uid==geteuid()&&!(st.st_mode&0077)&&st.st_nlink==1;close(fd);if(!safe||sqlite3_open(path,&s->db)!=SQLITE_OK)goto fail;sqlite3_busy_timeout(s->db,2000);if(sqlite3_exec(s->db,"PRAGMA synchronous=FULL;CREATE TABLE IF NOT EXISTS targets(device TEXT PRIMARY KEY,revision INTEGER,url TEXT,token TEXT,cloud INTEGER,nvr INTEGER,since INTEGER);CREATE TABLE IF NOT EXISTS jobs(device TEXT,revision INTEGER,kind TEXT,id INTEGER,state TEXT,attempts INTEGER,next INTEGER,error TEXT,PRIMARY KEY(device,revision,kind,id));CREATE INDEX IF NOT EXISTS copy_pending ON jobs(device,revision,state,next);UPDATE jobs SET state='retry_wait',next=0,error='server_restarted' WHERE state='uploading';",NULL,NULL,NULL)!=SQLITE_OK)goto fail;
#if VAVA_EXTERNAL_CURL
    if(curl_global_init(CURL_GLOBAL_DEFAULT)!=CURLE_OK||pthread_create(&s->thread,NULL,worker,s))goto fail;s->started=true;
#endif
    return s;
fail:external_copy_close(s);return NULL;
}
void external_copy_close(struct external_copy *s){if(!s)return;atomic_store(&s->stopping,true);if(s->started)pthread_join(s->thread,NULL);sqlite3_close(s->db);pthread_mutex_destroy(&s->lock);free(s);}
