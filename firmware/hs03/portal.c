/* HS03 1.4.0.54. The original pairing task owns the MCU hold, cancellation
 * word and worker lifetime. No new global storage or OS initialization. */
#include "form.h"
#include <stddef.h>
typedef uint32_t u32;
struct address { uint16_t family, port; u32 ip, pad[2]; };
struct record { u32 flags, host, slot; char ssid[32], key[32]; u32 paired; };
_Static_assert(sizeof(struct record)==80, "pair record ABI");
struct workspace { char req[3072]; struct setup_candidate fields; struct record previous, next; u32 frame[32], payload[18]; };
extern void *memset(void *,int,unsigned), *memcpy(void *,const void *,unsigned);
extern int strcmp(const char *,const char *);
extern void *allocate(unsigned), release(void *);
extern void *netif_find(const char *);
extern int dhcp_stop(void *), netif_up(void *), wpa_stop(void), stop_ap(void);
extern void notify_ip(void *,unsigned);
extern int set_wifi_pm(unsigned);
extern int wpa_start(const char *,const char *,unsigned);
extern void init_completion(void *);
extern unsigned wait_completion(void *,unsigned),ms_to_ticks(unsigned);
extern void start_ap(int,const char **), join_home(const char *,const char *,int);
extern int open_tcp(int,int,int), set_opt(int,int,int,const void *,unsigned);
extern int bind_ip(int,const void *,int),listen_ip(int,int),accept_ip(int,void *,int *);
extern int connect_ip(int,const void *,int),send_ip(int,const void *,int,int),recv_ip(int,void *,int,int),close_ip(int);
extern const char *serial_number(void);
extern u32 nonce_word(void),crc(unsigned,const void *,unsigned),parse_ip(const char *);
extern void guest_field(u32,void *),encode_frame(void *,int,void *,unsigned),report_pair(int),restart_host(void),sleep_ms(unsigned);
extern int pair_write(const struct record *),pair_read(void *);
extern const char page[],page_end[];
#define WORD(a) (*(volatile u32 *)(a))
#define BYTE(a) (*(volatile unsigned char *)(a))
#define PAIR ((const struct record *)0x40824044u)
#define TICKS WORD(0x4083a3f8u)
#define CANCEL WORD(0x4069c238u)
#define STA_READY ((void *)0x408241ccu)
#define RF_PM WORD(0x40812ba0u)
#define RF_DTIM WORD(0x40812b9cu)
#define LIVE_PM WORD(0x40812b24u)
#define EXTRA __attribute__((section(".pairtext"),noinline))

/* Replaces only the AP-enabled callback's helper. Keep the address that
 * start_ap installed and the driver notification, omit the lease server. */
EXTRA void static_ap_up(void) {
    void *nic=netif_find("wlan0");
    if(nic && !netif_up(nic))notify_ip(nic,1);
}

static int local(u32 ip) {
    return (ip&255)==10 || (ip&65535)==0xa8c0 || (ip&0xf0ff)==0x10ac;
}

/* Both inet_addr call sites use the literal pointer for the station.
 * Keep the legacy address and all other callers until a verified pairing. */
__attribute__((section(".endpoint"))) u32 endpoint(const char *s) {
    u32 host=PAIR->host;
    if(s==(const char *)0x404f9588 && PAIR->paired==1 && local(host))return host;
    return parse_ip(s);
}
static int timeout(int fd,int seconds) {
    int tv[2]={seconds,0};
    return set_opt(fd,1,20,tv,sizeof tv) || set_opt(fd,1,21,tv,sizeof tv);
}
static int send_all(int fd,const void *p,int n) {
    const char *b=p;
    while(n>0) {
        int sent=send_ip(fd,b,n,0);
        if(sent<=0)return 0;
        b+=sent;n-=sent;
    }
    return 1;
}
#define SEND(fd,lit) send_all((fd),(lit),sizeof(lit)-1)
static int prefix(const char *s,const char *p) {
    while(*p) {
        unsigned char a=*s++,b=*p++;
        if(a>='A' && a<='Z')a+=32;
        if(a!=b)return 0;
    }
    return 1;
}
enum { INVALID=0, ACCEPTED=1, REPLIED=2, FORBIDDEN=3 };
static int request(int fd,struct workspace *w,u32 begin) {
    char *s=w->req;
    const int limit=sizeof w->req-1;
    int used=0, length=0,post=0,host=0,origin=0,type=0,body=0;
    u32 opened=TICKS;
    while(TICKS-opened<400 && TICKS-begin<12000 && !CANCEL && used<limit) {
        int got=recv_ip(fd,s+used,limit-used,0);
        if(got<=0)return used?INVALID:REPLIED;
        int start=used;used+=got;
        for(int i=start;i<used;i++)if(!s[i])return 0;
        s[used]=0;
        if(!body) {
            for(int i=start<3?0:start-3;i+3<used;i++)if(prefix(s+i,"\r\n\r\n")){body=i+4;break;}
            if(!body)continue;
            post=prefix(s,"post /join http/1.1\r\n");
            if(!post && !prefix(s,"get / http/1.1\r\n"))return 0;
            for(int i=1;i<body-2;i++)if(s[i-1]=='\n') {
                char *p=s+i;
                if(prefix(p,"host:")) {if(host++ || !prefix(p,"host: 192.168.43.1\r\n"))return 0;}
                if(prefix(p,"origin:"))origin=!origin && prefix(p,"origin: http://192.168.43.1\r\n")?1:-1;
                if(prefix(p,"transfer-encoding:"))return 0;
                if(prefix(p,"content-type:")) {
                    static const char form[]="content-type: application/x-www-form-urlencoded";
                    if(type++ || !prefix(p,form))return INVALID;
                    p+=sizeof form-1;
                    if(*p==';'){p++;while(*p==' ')p++;if(!prefix(p,"charset=utf-8\r\n"))return INVALID;}
                    else if(!prefix(p,"\r\n"))return INVALID;
                }
                if(prefix(p,"content-length:")) {
                    if(length)return 0;
                    p+=15;while(*p==' ')p++;
                    while(*p>='0'&&*p<='9') {
                        length=length*10+*p++-'0';if(length>256)return 0;
                    }
                    if(!length || !prefix(p,"\r\n"))return 0;
                }
            }
            if(!host)return 0;
            if(!post) {
                if(origin<0)return FORBIDDEN;
                if(SEND(fd,"HTTP/1.1 200 OK\r\nContent-Type: text/html; charset=utf-8\r\nContent-Encoding: gzip\r\nCache-Control: no-store\r\nX-Frame-Options: DENY\r\nConnection: close\r\n\r\n"))
                    send_all(fd,page,(int)((uintptr_t)page_end-(uintptr_t)page));
                return REPLIED;
            }
            if(!type || !length)return INVALID;
        }
        if(used>=body+length) {
            /* Consume the bounded POST body before declining the origin, so
             * closing a socket with unread data doesn't reset the response. */
            if(origin!=1)return FORBIDDEN;
            if(used!=body+length || !setup_parse(&w->fields,s+body,length))return 0;
            memcpy(&w->next.host,w->fields.agent,4);
            if(!local(w->next.host))return 0;
            return SEND(fd,"HTTP/1.1 202 Accepted\r\nCache-Control: no-store\r\nContent-Length: 0\r\nConnection: close\r\n\r\n")?ACCEPTED:REPLIED;
        }
    }
    return 0;
}
static EXTRA int frame(int fd,struct workspace *w,unsigned cmd,unsigned n,int expect) {
    u32 *f=w->frame;
    encode_frame(f,cmd,w->payload,n);
    if(!send_all(fd,f,128))return 0;
    if(!expect)return 1;
    for(int i=0;i<128;) {
        int got=recv_ip(fd,(char *)f+i,128-i,0);
        if(got<=0)return 0;
        i+=got;
    }
    return f[0]==0xeb000001 && f[2]==cmd+1 && !f[3] && f[1]==crc(0,f+2,120);
}
static int connect_agent(u32 host) {
    struct address addr={2,0x1a3f,host,{0}};
    int fd=open_tcp(2,1,0);
    if(fd>=0 && (timeout(fd,4) || connect_ip(fd,&addr,16))) {close_ip(fd); return -1;}
    return fd;
}
/* Use both registration steps on the homeowner's LAN. The Agent selects the
 * slot. Ignore the legacy SSID/key in 401, keeping the browser's candidate. */
static int register_home(struct workspace *w,u32 started) {
    const char *serial=serial_number();
    if(!serial || !serial[0])return 0;
    int fd=connect_agent(w->next.host);
    if(fd<0)return 0;
    w->payload[0]=nonce_word(); guest_field(w->payload[0],w->payload+1);
    memcpy(w->payload+10,serial,32);
    int ok=frame(fd,w,400,72,1) && w->frame[4]<4;
    u32 slot=w->frame[4];
    if(ok)ok=frame(fd,w,402,0,0);
    close_ip(fd);
    if(!ok || CANCEL || TICKS-started>=3000)return 0;
    fd=connect_agent(w->next.host);
    if(fd<0)return 0;
    w->payload[0]=slot; memcpy(w->payload+1,serial,32);
    ok=frame(fd,w,1,36,1) && !CANCEL && TICKS-started<3000;
    if(ok) {
        w->next.paired=1;w->next.slot=slot;
        memcpy(w->next.ssid,w->fields.ssid,32);
        memcpy(w->next.key,w->fields.key,32);
        memcpy(&w->previous,PAIR,80);
        ok=!pair_write(&w->next) && !pair_read((void *)0x40824040);
        for(unsigned i=0;i<80;i++)if(((const unsigned char *)PAIR)[i]!=((unsigned char *)&w->next)[i])ok=0;
        if(ok)frame(fd,w,3,0,0);
        else pair_write(&w->previous);
    }
    close_ip(fd);
    return ok;
}
static int serve(struct workspace *w,u32 begin) {
    struct address addr={2,0x5000,0x012ba8c0,{0}}, peer;
    int server=open_tcp(2,1,0), done=0;
    if(server<0)return 0;
    if(!timeout(server,1) && !bind_ip(server,&addr,16) && !listen_ip(server,2)) {
        while(!CANCEL && TICKS-begin<12000) {
            int size=16,fd=accept_ip(server,&peer,&size);
            if(fd<0){sleep_ms(50);continue;}
            if(size==16 && (peer.ip&0xffffff)==0x2ba8c0 && !timeout(fd,2)) {
                int result=request(fd,w,begin);
                if(result==INVALID)SEND(fd,"HTTP/1.1 400 Bad Request\r\nContent-Length: 0\r\nConnection: close\r\n\r\n");
                if(result==FORBIDDEN)SEND(fd,"HTTP/1.1 403 Forbidden\r\nContent-Length: 0\r\nConnection: close\r\n\r\n");
                done=result==ACCEPTED;
            }
            close_ip(fd);
            if(done)break;
        }
    }
    close_ip(server);
    return done;
}
static int setup(struct workspace *w) {
    u32 begin=TICKS;
    void *nic=netif_find("wlan0");
    if(!nic)return 0;
    int late=WORD(0x40812748)!=0;
    if(late) {
        /* The button may also arrive after ordinary station startup. */
        dhcp_stop(nic);
        if(wpa_stop())return 0;
        sleep_ms(300);
    }
    if(WORD(0x40812748) || WORD(0x40812758) || CANCEL)return 0;
    static const char name[32]="HS03-Local";
    int early=RF_PM==0 && RF_DTIM==1;
    int was_on=LIVE_PM==1;
    /* The interval lets a stock Wi-Fi scan distinguish the boot paths
     * without UART, changing the SSID or transmitting any user data. */
    const char *interval=early?"100":late?"102":"101";
    if(was_on && (set_wifi_pm(0) || LIVE_PM))interval="103";
    const char *args[]={"6",name,"0","[HT20]","none",interval};
    start_ap(6,args);
    sleep_ms(1200);
    int running=WORD(0x40812758)!=0;
    int accepted=running && serve(w,begin);
    sleep_ms(accepted?1500:350);
    u32 trial=TICKS;
    int stopped=!running || stop_ap();
    if(early){RF_PM=1;RF_DTIM=10;}
    if(early || was_on)set_wifi_pm(1);
    if(stopped || WORD(0x40812758) || !accepted || CANCEL)return 0;
    BYTE(0x407d2d44)=0;
    /* Wait for event 3 as in the stock init, including after a fast wake. */
    BYTE(0x407d2d1c)=0;
    init_completion(STA_READY);
    if(wpa_start("wlan0","hisi",0))return 0;
    if(!wait_completion(STA_READY,ms_to_ticks(4000)) || CANCEL)return 0;
    BYTE(0x407d2d1c)=1;
    join_home(w->fields.ssid,w->fields.key,0);
    while(!CANCEL && TICKS-trial<1900) {
        if(BYTE(0x407d2d44))return register_home(w,trial);
        sleep_ms(100);
    }
    return 0;
}
void *portal(void *cancel) {
    (void)cancel;
    struct workspace *w=allocate(sizeof *w);
    int ok=0;
    if(w) {
        memset(w,0,sizeof *w);
        ok=setup(w);
        volatile unsigned char *p=(volatile unsigned char *)w;
        for(unsigned i=0;i<sizeof *w;i++)p[i]=0;
        release(w);
    }
    if(!CANCEL) {
        report_pair(ok);
        sleep_ms(1500);
        restart_host();
    }
    return 0;
}
