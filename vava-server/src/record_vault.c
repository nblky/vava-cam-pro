#include "record_vault.h"
#include "myvava.h"
#include <errno.h>
#include <fcntl.h>
#include <openssl/crypto.h>
#include <openssl/evp.h>
#include <openssl/pem.h>
#include <openssl/pkcs12.h>
#include <openssl/rsa.h>
#include <openssl/sha.h>
#include <pthread.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>
#define VAULT_HEADER 512u
#define VAULT_BLOCK 65536u
#define VAULT_SESSIONS 64u
struct record_vault {pthread_mutex_t lock;int dir;EVP_PKEY *public_key;uint8_t *pem;size_t pem_size;uint64_t next_unlock;struct {uint8_t token[32];EVP_PKEY *key;uint64_t until;} sessions[VAULT_SESSIONS];};
struct vault_writer {int fd;bool encrypted,failed;uint64_t bytes,index;size_t used;uint8_t key[32],header[VAULT_HEADER],buffer[VAULT_BLOCK];};
struct vault_reader {int fd;bool encrypted;uint64_t bytes;uint8_t key[32],header[VAULT_HEADER];};
static bool full(int fd,void *data,size_t n,off_t offset,bool writing){uint8_t *p=data;while(n){ssize_t k=writing?pwrite(fd,p,n,offset):pread(fd,p,n,offset);if(k<0&&errno==EINTR)continue;if(k<=0)return false;p+=k;n-=(size_t)k;offset+=k;}return true;}
static void p64(uint8_t *p,uint64_t n){for(unsigned i=0;i<8;++i)p[7-i]=(uint8_t)(n>>(8*i));}
static bool password_ok(const char *p){size_t n=p?strlen(p):0;return n>=12&&n<=128;}
static bool token_hash(const char *s,uint8_t out[32]){uint8_t raw[32];return s&&myvava_unhex(s,raw,32)&&SHA256(raw,32,out);}
static void sessions_clear(struct record_vault *v){for(unsigned i=0;i<VAULT_SESSIONS;++i){EVP_PKEY_free(v->sessions[i].key);OPENSSL_cleanse(&v->sessions[i],sizeof(v->sessions[i]));}}
struct record_vault *record_vault_open(const char *state){
    struct record_vault *v=calloc(1,sizeof(*v));if(!v)return NULL;v->dir=-1;pthread_mutex_init(&v->lock,NULL);v->dir=open(state,O_RDONLY|O_DIRECTORY|O_NOFOLLOW|O_CLOEXEC);if(v->dir<0)goto fail;
    int fd=openat(v->dir,"record-vault.pem",O_RDONLY|O_NOFOLLOW|O_CLOEXEC|O_NONBLOCK);if(fd<0){if(errno==ENOENT)return v;goto fail;}struct stat st;bool safe=!fstat(fd,&st)&&S_ISREG(st.st_mode)&&st.st_uid==geteuid()&&!(st.st_mode&0077)&&st.st_nlink==1&&st.st_size>0&&st.st_size<16384;
    if(safe){v->pem_size=(size_t)st.st_size;v->pem=malloc(v->pem_size);safe=v->pem&&full(fd,v->pem,v->pem_size,0,false);}close(fd);if(!safe)goto fail;
    BIO *b=BIO_new_mem_buf(v->pem,(int)v->pem_size);v->public_key=b?PEM_read_bio_PUBKEY(b,NULL,NULL,NULL):NULL;BIO_free(b);if(!v->public_key||EVP_PKEY_base_id(v->public_key)!=EVP_PKEY_RSA||EVP_PKEY_bits(v->public_key)!=3072)goto fail;return v;
fail:record_vault_close(v);return NULL;
}
void record_vault_close(struct record_vault *v){if(!v)return;sessions_clear(v);EVP_PKEY_free(v->public_key);free(v->pem);if(v->dir>=0)close(v->dir);pthread_mutex_destroy(&v->lock);free(v);}
bool record_vault_configured(struct record_vault *v){if(!v)return false;pthread_mutex_lock(&v->lock);bool ok=v->public_key!=NULL;pthread_mutex_unlock(&v->lock);return ok;}
int record_vault_setup(struct record_vault *v,const char *password){
    if(!v||!password_ok(password))return 400;pthread_mutex_lock(&v->lock);int result=503;if(v->public_key){result=409;goto done;}
    EVP_PKEY_CTX *ctx=EVP_PKEY_CTX_new_id(EVP_PKEY_RSA,NULL);EVP_PKEY *key=NULL;BIO *b=BIO_new(BIO_s_mem());bool ok=ctx&&b&&EVP_PKEY_keygen_init(ctx)>0&&EVP_PKEY_CTX_set_rsa_keygen_bits(ctx,3072)>0&&EVP_PKEY_keygen(ctx,&key)>0;EVP_PKEY_CTX_free(ctx);
    PKCS8_PRIV_KEY_INFO *private=ok?EVP_PKEY2PKCS8(key):NULL;X509_SIG *encrypted=private?PKCS8_encrypt(-1,EVP_aes_256_cbc(),password,(int)strlen(password),NULL,0,600000,private):NULL;
    ok=encrypted&&PEM_write_bio_PUBKEY(b,key)==1&&PEM_write_bio_PKCS8(b,encrypted)==1;PKCS8_PRIV_KEY_INFO_free(private);X509_SIG_free(encrypted);
    char temporary[64];uint8_t random[8];if(!myvava_random(random,sizeof(random))){BIO_free(b);EVP_PKEY_free(key);goto done;}char suffix[17];myvava_hex(random,8,suffix);snprintf(temporary,sizeof(temporary),"record-vault-%s.tmp",suffix);
    char *data=NULL;long size=ok?BIO_get_mem_data(b,&data):0;uint8_t *copy=size>0?malloc((size_t)size):NULL;int fd=-1;if(copy)memcpy(copy,data,(size_t)size);
    if(copy)fd=openat(v->dir,temporary,O_WRONLY|O_CREAT|O_EXCL|O_NOFOLLOW|O_CLOEXEC,0600);
    ok=fd>=0&&full(fd,copy,(size_t)size,0,true)&&!fsync(fd);if(fd>=0)close(fd);
    /* Publish without replacing an existing key: losing this key loses all recordings. */
    if(ok)ok=!linkat(v->dir,temporary,v->dir,"record-vault.pem",0);
    if(ok)ok=!unlinkat(v->dir,temporary,0)&&!fsync(v->dir);
    if(ok){v->pem=copy;v->pem_size=(size_t)size;BIO *pub=BIO_new_mem_buf(copy,(int)size);v->public_key=pub?PEM_read_bio_PUBKEY(pub,NULL,NULL,NULL):NULL;BIO_free(pub);ok=v->public_key!=NULL;copy=NULL;}
    if(!ok)(void)unlinkat(v->dir,temporary,0);free(copy);BIO_free(b);EVP_PKEY_free(key);result=ok?200:503;
done:pthread_mutex_unlock(&v->lock);return result;
}
int record_vault_unlock(struct record_vault *v,const char *token,const char *password){
    uint8_t hash[32];if(!v||!password_ok(password)||!token_hash(token,hash))return 400;pthread_mutex_lock(&v->lock);uint64_t now=myvava_millis();int result=503;if(!v->public_key){result=409;goto done;}if(now<v->next_unlock){result=429;goto done;}v->next_unlock=now+1000;
    BIO *b=BIO_new_mem_buf(v->pem,(int)v->pem_size);EVP_PKEY *pub=b?PEM_read_bio_PUBKEY(b,NULL,NULL,NULL):NULL;EVP_PKEY *key=pub?PEM_read_bio_PrivateKey(b,NULL,NULL,(void *)password):NULL;EVP_PKEY_free(pub);BIO_free(b);if(!key){result=403;goto done;}
    if(EVP_PKEY_eq(key,v->public_key)!=1){EVP_PKEY_free(key);goto done;}unsigned slot=VAULT_SESSIONS;
    for(unsigned i=0;i<VAULT_SESSIONS;++i){if(v->sessions[i].key&&(!memcmp(hash,v->sessions[i].token,32)||now>=v->sessions[i].until)){EVP_PKEY_free(v->sessions[i].key);memset(&v->sessions[i],0,sizeof(v->sessions[i]));}if(!v->sessions[i].key&&slot==VAULT_SESSIONS)slot=i;}
    if(slot==VAULT_SESSIONS){EVP_PKEY_free(key);result=429;goto done;}memcpy(v->sessions[slot].token,hash,32);v->sessions[slot].key=key;v->sessions[slot].until=now+43200000;result=200;
done:pthread_mutex_unlock(&v->lock);return result;
}
static EVP_PKEY *session_key(struct record_vault *v,const char *token){
    uint8_t hash[32];if(!token_hash(token,hash))return NULL;uint64_t now=myvava_millis();EVP_PKEY *key=NULL;
    for(unsigned i=0;i<VAULT_SESSIONS;++i){if(v->sessions[i].key&&v->sessions[i].until<=now){EVP_PKEY_free(v->sessions[i].key);OPENSSL_cleanse(&v->sessions[i],sizeof(v->sessions[i]));}if(v->sessions[i].key&&!CRYPTO_memcmp(hash,v->sessions[i].token,32))key=v->sessions[i].key;}return key;
}
void record_vault_lock_all(struct record_vault *v){if(!v)return;pthread_mutex_lock(&v->lock);sessions_clear(v);pthread_mutex_unlock(&v->lock);}
bool record_vault_unlocked(struct record_vault *v,const char *token){if(!v)return false;pthread_mutex_lock(&v->lock);bool ok=session_key(v,token)!=NULL;pthread_mutex_unlock(&v->lock);return ok;}
void record_vault_lock(struct record_vault *v,const char *token){uint8_t hash[32];if(!v||!token_hash(token,hash))return;pthread_mutex_lock(&v->lock);for(unsigned i=0;i<VAULT_SESSIONS;++i)if(v->sessions[i].key&&!CRYPTO_memcmp(hash,v->sessions[i].token,32)){EVP_PKEY_free(v->sessions[i].key);OPENSSL_cleanse(&v->sessions[i],sizeof(v->sessions[i]));}pthread_mutex_unlock(&v->lock);}
static bool wrap(EVP_PKEY *key,bool decrypt,const uint8_t *in,size_t n,uint8_t *out,size_t *size){EVP_PKEY_CTX *c=EVP_PKEY_CTX_new(key,NULL);bool ok=c&&(decrypt?EVP_PKEY_decrypt_init(c):EVP_PKEY_encrypt_init(c))>0&&EVP_PKEY_CTX_set_rsa_padding(c,RSA_PKCS1_OAEP_PADDING)>0&&EVP_PKEY_CTX_set_rsa_oaep_md(c,EVP_sha256())>0&&EVP_PKEY_CTX_set_rsa_mgf1_md(c,EVP_sha256())>0&&(decrypt?EVP_PKEY_decrypt(c,out,size,in,n):EVP_PKEY_encrypt(c,out,size,in,n))>0;EVP_PKEY_CTX_free(c);return ok;}
struct vault_writer *record_vault_writer(struct record_vault *v,int fd,bool encrypted){
    if(fd<0||!v)return NULL;struct vault_writer *w=calloc(1,sizeof(*w));if(!w)return NULL;w->fd=fd;w->encrypted=encrypted;if(!encrypted)return w;
    memcpy(w->header,"VAVA-NVR1",9);size_t n=384;pthread_mutex_lock(&v->lock);bool ok=v->public_key&&myvava_random(w->key,32)&&myvava_random(w->header+16,32)&&wrap(v->public_key,false,w->key,32,w->header+64,&n)&&n==384;pthread_mutex_unlock(&v->lock);
    if(ok)ok=full(fd,w->header,VAULT_HEADER,0,true);if(!ok){record_vault_abort(w);return NULL;}return w;
}
static bool block(struct vault_writer *w){if(!w->used)return true;uint8_t cipher[VAULT_BLOCK+16],nonce[12],aad[VAULT_HEADER+12];memcpy(aad,w->header,VAULT_HEADER);p64(aad+VAULT_HEADER,w->index);unsigned n=(unsigned)w->used;aad[VAULT_HEADER+8]=(uint8_t)(n>>24);aad[VAULT_HEADER+9]=(uint8_t)(n>>16);aad[VAULT_HEADER+10]=(uint8_t)(n>>8);aad[VAULT_HEADER+11]=(uint8_t)n;
    memcpy(nonce,w->header+16,4);p64(nonce+4,w->index);EVP_CIPHER_CTX *c=EVP_CIPHER_CTX_new();int k=0,last=0;bool ok=c&&EVP_EncryptInit_ex(c,EVP_aes_256_gcm(),NULL,w->key,nonce)==1&&EVP_EncryptUpdate(c,NULL,&k,aad,sizeof(aad))==1&&EVP_EncryptUpdate(c,cipher,&k,w->buffer,(int)w->used)==1&&k==(int)w->used&&EVP_EncryptFinal_ex(c,cipher+k,&last)==1&&last==0&&EVP_CIPHER_CTX_ctrl(c,EVP_CTRL_GCM_GET_TAG,16,cipher+w->used)==1;
    EVP_CIPHER_CTX_free(c);if(ok)ok=full(w->fd,cipher,w->used+16,(off_t)(VAULT_HEADER+w->index*(VAULT_BLOCK+16)),true);if(ok){++w->index;w->used=0;}OPENSSL_cleanse(cipher,sizeof(cipher));return ok;
}
static bool final_tag(const uint8_t key[32],const uint8_t header[VAULT_HEADER],uint64_t bytes,uint8_t tag[16]){uint8_t nonce[12],aad[VAULT_HEADER+8],unused[16];memcpy(nonce,header+16,4);memset(nonce+4,255,8);memcpy(aad,header,VAULT_HEADER);p64(aad+VAULT_HEADER,bytes);EVP_CIPHER_CTX *c=EVP_CIPHER_CTX_new();int n=0;bool ok=c&&EVP_EncryptInit_ex(c,EVP_aes_256_gcm(),NULL,key,nonce)==1&&EVP_EncryptUpdate(c,NULL,&n,aad,sizeof(aad))==1&&EVP_EncryptFinal_ex(c,unused,&n)==1&&EVP_CIPHER_CTX_ctrl(c,EVP_CTRL_GCM_GET_TAG,16,tag)==1;EVP_CIPHER_CTX_free(c);return ok;}
bool record_vault_write(struct vault_writer *w,const void *data,size_t n){if(!w||w->failed||n>UINT64_MAX-w->bytes)return false;const uint8_t *p=data;size_t original=n;if(!w->encrypted){if(!full(w->fd,(void *)data,n,(off_t)w->bytes,true)){w->failed=true;return false;}}else while(n){size_t k=VAULT_BLOCK-w->used;if(k>n)k=n;memcpy(w->buffer+w->used,p,k);w->used+=k;p+=k;n-=k;if(w->used==VAULT_BLOCK&&!block(w)){w->failed=true;return false;}}w->bytes+=original;return true;}
bool record_vault_finish(struct vault_writer *w,uint64_t *bytes){if(!w)return false;bool ok=!w->failed&&(!w->encrypted||block(w));if(ok&&w->encrypted){uint8_t tag[16];ok=final_tag(w->key,w->header,w->bytes,tag)&&full(w->fd,tag,16,(off_t)(VAULT_HEADER+w->bytes+16*w->index),true);}if(ok)ok=!fsync(w->fd);if(bytes)*bytes=w->bytes;record_vault_abort(w);return ok;}
void record_vault_abort(struct vault_writer *w){if(w){OPENSSL_cleanse(w,sizeof(*w));free(w);}}
struct vault_reader *record_vault_reader(struct record_vault *v,const char *token,int fd,bool encrypted,uint64_t bytes){
    if(!v||fd<0||bytes>INT64_MAX/2)return NULL;struct vault_reader *r=calloc(1,sizeof(*r));if(!r)return NULL;r->fd=fd;r->encrypted=encrypted;r->bytes=bytes;struct stat st;uint64_t physical=encrypted?VAULT_HEADER+bytes+16*((bytes+VAULT_BLOCK-1)/VAULT_BLOCK)+16:bytes;bool ok=!fstat(fd,&st)&&st.st_size>=0&&(uint64_t)st.st_size==physical;
    if(ok&&encrypted){ok=full(fd,r->header,VAULT_HEADER,0,false)&&!memcmp(r->header,"VAVA-NVR1",9);uint8_t unwrapped[384],expected[16],tag[16];size_t n=sizeof(unwrapped);pthread_mutex_lock(&v->lock);EVP_PKEY *key=session_key(v,token);ok=ok&&key&&wrap(key,true,r->header+64,384,unwrapped,&n)&&n==32;pthread_mutex_unlock(&v->lock);if(ok){memcpy(r->key,unwrapped,32);ok=final_tag(r->key,r->header,bytes,expected)&&full(fd,tag,16,(off_t)(physical-16),false)&&!CRYPTO_memcmp(expected,tag,16);}OPENSSL_cleanse(unwrapped,sizeof(unwrapped));}if(!ok){record_vault_reader_close(r);return NULL;}return r;
}
int record_vault_read(struct vault_reader *r,uint64_t offset,void *out,size_t n){if(!r||!out||n>VAULT_BLOCK||offset>r->bytes)return -1;if(n>r->bytes-offset)n=(size_t)(r->bytes-offset);if(!r->encrypted)return full(r->fd,out,n,(off_t)offset,false)?(int)n:-1;size_t total=n;uint8_t cipher[VAULT_BLOCK+16],plain[VAULT_BLOCK],nonce[12],aad[VAULT_HEADER+12];
    while(n){uint64_t index=offset/VAULT_BLOCK,begin=index*VAULT_BLOCK;size_t size=(size_t)(r->bytes-begin);if(size>VAULT_BLOCK)size=VAULT_BLOCK;memcpy(aad,r->header,VAULT_HEADER);p64(aad+VAULT_HEADER,index);aad[VAULT_HEADER+8]=(uint8_t)(size>>24);aad[VAULT_HEADER+9]=(uint8_t)(size>>16);aad[VAULT_HEADER+10]=(uint8_t)(size>>8);aad[VAULT_HEADER+11]=(uint8_t)size;memcpy(nonce,r->header+16,4);p64(nonce+4,index);
        EVP_CIPHER_CTX *c=EVP_CIPHER_CTX_new();int k=0,last=0;bool ok=full(r->fd,cipher,size+16,(off_t)(VAULT_HEADER+index*(VAULT_BLOCK+16)),false)&&c&&EVP_DecryptInit_ex(c,EVP_aes_256_gcm(),NULL,r->key,nonce)==1&&EVP_DecryptUpdate(c,NULL,&k,aad,sizeof(aad))==1&&EVP_DecryptUpdate(c,plain,&k,cipher,(int)size)==1&&k==(int)size&&EVP_CIPHER_CTX_ctrl(c,EVP_CTRL_GCM_SET_TAG,16,cipher+size)==1&&EVP_DecryptFinal_ex(c,plain+k,&last)==1;EVP_CIPHER_CTX_free(c);if(!ok){OPENSSL_cleanse(plain,sizeof(plain));return -1;}size_t skip=(size_t)(offset-begin),copy=size-skip;if(copy>n)copy=n;memcpy(out,plain+skip,copy);out=(uint8_t *)out+copy;offset+=copy;n-=copy;
    }OPENSSL_cleanse(plain,sizeof(plain));return (int)total;
}
void record_vault_reader_close(struct vault_reader *r){if(r){OPENSSL_cleanse(r,sizeof(*r));free(r);}}
