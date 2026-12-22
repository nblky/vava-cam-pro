/* Offline exercise of the real command barriers and NOR receiver. Substitute
 * USB packets, the clock and the nor.wire sink. Never enumerate devices. */
#include <assert.h>
#include <libusb.h>
#include <stdio.h>
#include <string.h>
#include <time.h>

static int bulk(libusb_device_handle *,unsigned char,unsigned char *,int,int *,unsigned);
static int seconds;
static int now(clockid_t id, struct timespec *t)
{
    assert(id==CLOCK_MONOTONIC);
    t->tv_sec=seconds; t->tv_nsec=0;
    return 0;
}
static FILE *sink(const char *name,const char *mode)
{
    assert(!strcmp(name,"nor.wire") && !strcmp(mode,"wbx"));
    return fopen("/dev/null","wb");
}
#define ONE_HOST_TEST
#define clock_gettime now
#define libusb_bulk_transfer bulk
#define fopen sink
#include "one_host.c"

#define A "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
#define B "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"
#define TOKEN "07edf934d32a0b80e2b7adae27430cee"
#define STALE "07edf934d32a0b80e2b7adae27430cef"
#define PROFILE "boot messages\r\n" TAG "profile=" HS03_PROFILE "\n"
#define BEGIN "BEGIN " TOKEN "\n"
#define BACKUP TAG "backup=" TOKEN "\n"
#define CHECK "CHECK " TOKEN " " A " " B " " A " " B " " A "\n"
#define INSTALL "INSTALL " TOKEN " " B "\n"
#define MAP TAG "mapped_root=verified\n"
#define FIRST TAG "before=1 sha256=" A "\n"
#define SECOND TAG "before=2 sha256=" A "\n"
#define PREFLIGHT MAP FIRST SECOND TAG "ready=" B "\n"
#define BLOCK1 TAG "verified=1 offset=420000\n"
#define BLOCK2 TAG "verified=2 offset=080000\n"
#define PAIR1 TAG "verified=1 offset=520000\n"
#define AFTER TAG "after=1 sha256=" B "\n" TAG "after=2 sha256=" B "\n" TAG "complete=" B "\n"

static struct scenario {
    const char *boot, *begin, *backup, *check, *preflight, *permit, *finish;
    int split, fail_out;
    bool timeout, short_backup;
} test;
static const struct scenario valid={
    .boot=PROFILE,.begin=BEGIN,.backup=BACKUP,.check=CHECK,.preflight=PREFLIGHT,
    .permit=INSTALL,.finish=BLOCK1 BLOCK2 AFTER
};
static int writer, commands, remaining;
static const char *stream;

static void respond(const char *s)
{
    if(!s) { close(writer); writer=-1; return; }
    assert(write(writer,s,strlen(s))==(ssize_t)strlen(s));
}

static int bulk(libusb_device_handle *h,unsigned char ep,unsigned char *p,int size,int *n,unsigned timeout)
{
    assert(h==(libusb_device_handle *)&test && timeout);
    if(ep==1) {
        const char *want[]={BEGIN,"READ " TOKEN "\n",CHECK,INSTALL};
        assert(commands<4 && (int)strlen(want[commands])==size && !memcmp(p,want[commands],size));
        if(++commands==test.fail_out) return LIBUSB_ERROR_NO_DEVICE;
        *n=size;
        if(commands==1) stream=test.backup;
        if(commands==2) remaining=2*(16+2048*(4096+8))+8;
        if(commands==3) stream=test.preflight;
        if(commands==4) stream=test.finish;
        return 0;
    }
    assert(ep==0x81);
    if(test.timeout) { seconds+=1; *n=0; return LIBUSB_ERROR_TIMEOUT; }
    if(commands==2) {
        assert(size==16384 && remaining>0);
        if(test.short_backup && remaining<size) return LIBUSB_ERROR_NO_DEVICE;
        *n=remaining<size?remaining:size;
        memset(p,0,*n);
        remaining-=*n;
        if(!remaining) respond(test.check);
        return 0;
    }
    if(!*stream) return LIBUSB_ERROR_NO_DEVICE;
    assert(size==512);
    if(test.split) size=test.split;
    *n=(int)strlen(stream)<size?(int)strlen(stream):size;
    memcpy(p,stream,*n);
    stream+=*n;
    if(!*stream && commands==0) respond(test.begin);
    if(!*stream && commands==3) respond(test.permit);
    return 0;
}

static void run(bool success,int expected)
{
    int fds[2];
    assert(!pipe(fds));
    writer=fds[1]; commands=seconds=0; stream=test.boot;
    struct session s={.h=(libusb_device_handle *)&test,.in=0x81,.out=1,.control=fds[0]};
    assert(transaction(&s)==success && commands==expected);
    if(writer>=0) close(writer);
    close(fds[0]);
    test=valid;
}

int main(void)
{
    (void)serial;
    test=valid;
    run(true,4);
    test.split=1; run(true,4);
    char boot[5000];
    memset(boot,'x',4096); strcpy(boot+4096,"\n\n" PROFILE);
    test.boot=boot; run(true,4);
    test.finish=TAG "verified=1 offset=080000\n" AFTER; run(true,4);
    test.finish=PAIR1 AFTER; run(HS03_CLEAR_PAIRING,4);
    test.finish=PAIR1 BLOCK2 AFTER; run(HS03_CLEAR_PAIRING,4);
    test.finish=PAIR1 TAG "verified=2 offset=510000\n" AFTER; run(false,4);
    test.finish=BLOCK1 TAG "verified=2 offset=520000\n" AFTER; run(false,4);
    test.check="SKIP " TOKEN "\n"; run(true,2);
    test.boot=TAG "profile=wrong\n"; run(false,0);
    test.boot=BACKUP; run(false,0);
    test.boot=PROFILE BACKUP; run(false,0);
    test.timeout=true; run(false,0);
    test.begin=NULL; run(false,0);
    test.begin=BEGIN CHECK; run(false,0);
    test.begin="BEGIN " TOKEN "f\n"; run(false,0);
    test.begin="BEGIN a\n"; run(false,0);
    test.begin="BEGIN 07edf934d32a0b80e2b7adae27430ceF\n"; run(false,0);
    test.begin="START " TOKEN "\n"; run(false,0);
    test.backup=TAG "backup=" STALE "\n"; run(false,1);
    test.backup=BACKUP MAP; run(false,1);
    test.short_backup=true; run(false,2);
    test.check=NULL; run(false,2);
    test.check=BEGIN; run(false,2);
    test.check=CHECK INSTALL; run(false,2);
    test.check="SKIP " STALE "\n"; run(false,2);
    test.check="CHECK " STALE " " A " " B " " A " " B " " A "\n"; run(false,2);
    test.check="CHECK " TOKEN " " A " " B " " A " " B " xyz\n"; run(false,2);
    test.preflight=MAP SECOND FIRST; run(false,3);
    test.preflight=MAP FIRST TAG "before=2 sha256=" B "\n"; run(false,3);
    test.preflight=MAP TAG "error=flash_mismatch\n"; run(false,3);
    test.preflight=PREFLIGHT BLOCK1; run(false,3);
    test.permit=NULL; run(false,3);
    test.permit="INSTALL " TOKEN " " A "\n"; run(false,3);
    test.permit="INSTALL " STALE " " B "\n"; run(false,3);
    for(int i=1;i<=4;i++) { test.fail_out=i; run(false,i); }
    test.finish=BLOCK1; run(false,4);
    test.finish=AFTER; run(false,4);
    test.finish=BLOCK1 BLOCK1 AFTER; run(false,4);
    test.finish=BLOCK1 TAG "verified=2 offset=430000\n" AFTER; run(false,4);
    test.finish=TAG "verified=1 offset=480000\n" AFTER; run(false,4);
    test.finish=BLOCK1 TAG "after=1 sha256=" A "\n"; run(false,4);
    test.finish=BLOCK1 TAG "after=1 sha256=" B "\n" TAG "after=2 sha256=" A "\n"; run(false,4);
    test.finish=BLOCK1 AFTER BLOCK1; run(false,4);
    fprintf(stderr,"PASS single-session USB: profile, nonce, fragmented, coalesced, resume, skip, disconnect, control gates, order and hashes.\n");
    return 0;
}
