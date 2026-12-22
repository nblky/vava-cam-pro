/* One RAM boot, one Linux USB handle. spi_transport.h is the unmodified
 * sender, serial discovery and command helper from hs03_spi_host.c. */
#include "spi_transport.h"
#include <poll.h>

#define TAG "HS03-ONE "
#define HEX "0123456789abcdef"
_Static_assert(sizeof(HS03_PROFILE)==33, "RAM profile");

struct session {
    libusb_device_handle *h;
    int in, out, control;
    int64_t deadline;
    unsigned char packet[512];
    int pos, len;
    char line[256];
};

/* Never forward arbitrary USB data to stdout (the runner parses stdout).
 * Only boot may have unrelated kernel logs. Keep coalesced status lines. */
static bool status_line(struct session *s, bool boot)
{
    size_t n=0;
    bool discard=false;
    while(ms()<s->deadline) {
        if(s->pos==s->len) {
            s->pos=s->len=0;
            int err=libusb_bulk_transfer(s->h,s->in,s->packet,sizeof(s->packet),&s->len,1000);
            if(err && err!=LIBUSB_ERROR_TIMEOUT) { puts("serial=disconnected"); return false; }
            if(!s->len) continue;
        }
        unsigned char c=s->packet[s->pos++];
        if(discard) {
            if(c=='\n') { n=0; discard=false; }
            continue;
        }
        if(c!='\n') {
            if(!c || n==sizeof(s->line)-1) {
                if(!boot || (n>=sizeof(TAG)-1 && !memcmp(s->line,TAG,sizeof(TAG)-1)))
                    return false;
                discard=true;
                continue;
            }
            s->line[n++]=(char)c;
            continue;
        }
        if(n && s->line[n-1]=='\r') --n;
        s->line[n]='\0';
        if(boot && strncmp(s->line,TAG,sizeof(TAG)-1)) { n=0; continue; }
        const char prefix[]=TAG "error=";
        if(!strncmp(s->line,prefix,sizeof(prefix)-1)) {
            const char *code=s->line+sizeof(prefix)-1;
            if(*code && strlen(code)<=48 && !code[strspn(code,"abcdefghijklmnopqrstuvwxyz0123456789_-")])
                puts(s->line);
            return false;
        }
        return true;
    }
    puts("serial=timeout");
    return false;
}

static bool expect(struct session *s, const char *label, const char *digest, bool barrier)
{
    char want[128];
    snprintf(want,sizeof(want),TAG "%s%s",label,digest);
    if(!status_line(s,false) || strcmp(s->line,want) || (barrier && s->pos!=s->len))
        return false;
    puts(want);
    return true;
}

/* Each authorization is a single small pipe write from the Mac runner.
 * A partial command, early second command or closed pipe cannot authorize. */
static bool decision(int fd, char *buf, size_t cap)
{
    struct pollfd p={.fd=fd,.events=POLLIN};
    if(poll(&p,1,120000)!=1 || !(p.revents&POLLIN)) return false;
    ssize_t n=read(fd,buf,cap-1);
    if(n<2 || buf[n-1]!='\n') return false;
    for(ssize_t i=0;i<n-1;i++) if(buf[i]<' ' || buf[i]>'~') return false;
    buf[n]=0;
    return true;
}

static bool check_request(const char *buf, const char *token, char *before, char *after)
{
    char start[sizeof("CHECK ")+32+1];
    snprintf(start,sizeof(start),"CHECK %s ",token);
    if(strncmp(buf,start,sizeof(start)-1)) return false;
    const char *p=buf+sizeof(start)-1;
    for(int i=0;i<5;i++,p+=65) {
        if(strspn(p,HEX)!=64 || p[64]!=(i==4?'\n':' ')) return false;
        if(i<2) memcpy(i?after:before,p,64);
    }
    return !*p && strcmp(before,after);
}

static bool transaction(struct session *s)
{
    char buf[512], before[65]={0}, after[65]={0};
    s->deadline=ms()+120000;
    if(!status_line(s,true) || strcmp(s->line,TAG "profile=" HS03_PROFILE) || s->pos!=s->len) return false;
    puts(s->line);
    /* The reusable image identifies the profile. The Mac supplies a fresh
     * nonce only after matching that profile on the same USB connection. */
    char token[33]={0}, request[128];
    if(!decision(s->control,buf,sizeof(buf)) || strlen(buf)!=6+32+1 ||
       strncmp(buf,"BEGIN ",6) || strspn(buf+6,HEX)!=32) return false;
    memcpy(token,buf+6,32);
    s->deadline=ms()+60000;
    if(!command(s->h,s->out,buf) || !expect(s,"backup=",token,true)) return false;
    snprintf(request,sizeof(request),"READ %s\n",token);
    if(!command(s->h,s->out,request) || !receive_nor(s->h,s->in)) return false;
    puts("backup_received=1");
    if(!decision(s->control,buf,sizeof(buf))) return false;
    snprintf(request,sizeof(request),"SKIP %s\n",token);
    if(!strcmp(buf,request)) return true;
    if(!check_request(buf,token,before,after) || !command(s->h,s->out,buf)) return false;

    s->deadline=ms()+120000;
    if(!expect(s,"mapped_root=verified","",false) ||
       !expect(s,"before=1 sha256=",before,false) ||
       !expect(s,"before=2 sha256=",before,false) ||
       !expect(s,"ready=",after,true)) return false;
    snprintf(request,sizeof(request),"INSTALL %s %s\n",token,after);
    if(!decision(s->control,buf,sizeof(buf)) || strcmp(buf,request) || !command(s->h,s->out,request))
        return false;
    puts("install_sent=1");

    s->deadline=ms()+420000;
    unsigned last=0x480000, count=0;
    for(;;) {
        if(!status_line(s,false)) return false;
        char want[128];
        snprintf(want,sizeof(want),TAG "after=1 sha256=%s",after);
        if(count && !strcmp(s->line,want)) { puts(want); break; }
        int n=snprintf(want,sizeof(want),TAG "verified=%u offset=",count+1);
        const char *p=s->line+n;
        if(strncmp(s->line,want,n) || strspn(p,HEX)!=6 || p[6]) return false;
        unsigned off=(unsigned)strtoul(p,NULL,16);
        if(HS03_CLEAR_PAIRING && !count && off==0x520000) {
            /* Optional first block only. Keep the upper app bound in force. */
            count++;
            puts(s->line);
            continue;
        }
        if((off&0xffff) || off<0x080000 || off>=last) return false;
        last=off; count++;
        puts(s->line);
    }
    return expect(s,"after=2 sha256=",after,false) && expect(s,"complete=",after,true);
}

#ifndef ONE_HOST_TEST
int main(int argc,char **argv)
{
    if(argc!=2 || strcmp(argv[1],"--marker") || strspn(HS03_PROFILE,HEX)!=32) return 2;
    /* send_ram reads the initial paired line, then decision uses the same fd. */
    if(setvbuf(stdin,NULL,_IONBF,0) || send_ram(argc,argv) || libusb_init(NULL)) return 1;
    struct session s={.control=STDIN_FILENO};
    int64_t end=ms()+65000;
    while(ms()<end && !(s.h=serial(&s.in,&s.out))) usleep(100000);
    bool ok=false;
    if(s.h) {
        puts("serial=connected");
        ok=transaction(&s);
        libusb_release_interface(s.h,0);
        libusb_close(s.h);
    } else puts("serial=missing");
    libusb_exit(NULL);
    return ok?0:1;
}
#endif
