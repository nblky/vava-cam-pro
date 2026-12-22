/* Run the real Mac transaction over a local socket, without libusb discovery. */
#include <libusb.h>
#include <unistd.h>
#include <poll.h>
#include <assert.h>

static int link_fd;
static int transfer(libusb_device_handle *h,unsigned char ep,unsigned char *data,
                    int size,int *actual,unsigned timeout)
{
    assert(!h && (ep==1 || ep==0x81));
    struct pollfd p={.fd=link_fd,.events=ep==1?POLLOUT:POLLIN};
    *actual=0;
    if(poll(&p,1,(int)timeout)<=0) return LIBUSB_ERROR_TIMEOUT;
    ssize_t n=ep==1?write(link_fd,data,size):read(link_fd,data,size);
    if(n<=0) return LIBUSB_ERROR_NO_DEVICE;
    *actual=(int)n;
    return 0;
}

#define ONE_HOST_TEST
#define libusb_bulk_transfer transfer
#include "one_host.c"

int main(int argc,char **argv)
{
    (void)serial;
    assert(argc==2 && strspn(HS03_PROFILE,HEX)==32);
    link_fd=atoi(argv[1]);
    assert(link_fd>2);
    setvbuf(stdin,NULL,_IONBF,0);
    setvbuf(stdout,NULL,_IOLBF,0);
    puts("waiting_for_session_check=1");
    char gate[16];
    if(!fgets(gate,sizeof gate,stdin) || strcmp(gate,"paired\n")) return 1;
    struct session s={.in=0x81,.out=1,.control=STDIN_FILENO};
    return transaction(&s)?0:1;
}
