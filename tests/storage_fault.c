/* Test-only I/O failures in an isolated recording directory. */
#define _DARWIN_C_SOURCE
#define _POSIX_C_SOURCE 200809L
#include <dlfcn.h>
#include <errno.h>
#include <fcntl.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
static int failure(int fd,const char *operation){
    const char *marker=getenv("MYVAVA_TEST_FAIL_MARKER"),*directory=getenv("MYVAVA_TEST_FAIL_DIRECTORY");char path[2048]={0};
    if(!marker||!directory)return 0;
#ifdef __APPLE__
    if(fcntl(fd,F_GETPATH,path))return 0;
#else
    char link[64];snprintf(link,sizeof(link),"/proc/self/fd/%d",fd);ssize_t n=readlink(link,path,sizeof(path)-1);if(n<=0)return 0;path[n]=0;
#endif
    size_t length=strlen(directory);if(strncmp(path,directory,length)||path[length]!='/')return 0;
    int input=open(marker,O_RDONLY);if(input<0)return 0;char mode[64]={0};ssize_t got=read(input,mode,sizeof(mode)-1);close(input);
    if(got<=0||strncmp(mode,operation,strlen(operation))||mode[strlen(operation)]!=':')return 0;
    int error=atoi(mode+strlen(operation)+1);if(error!=ENOSPC&&error!=EROFS&&error!=EIO&&!(error==EOPNOTSUPP&&!strcmp(operation,"linkat")))return 0;
    char entered[2048];snprintf(entered,sizeof(entered),"%s.entered",marker);int report=open(entered,O_WRONLY|O_CREAT,0600);if(report>=0)close(report);return error;
}
static ssize_t fail_write(int fd,const void *data,size_t size){int e=failure(fd,"write");if(e){errno=e;return -1;}
#ifdef __APPLE__
    return write(fd,data,size);
#else
    ssize_t (*next)(int,const void *,size_t);void *symbol=dlsym(RTLD_NEXT,"write");memcpy(&next,&symbol,sizeof(next));return next(fd,data,size);
#endif
}
static int fail_fsync(int fd){int e=failure(fd,"fsync");if(e){errno=e;return -1;}
#ifdef __APPLE__
    return fsync(fd);
#else
    int (*next)(int);void *symbol=dlsym(RTLD_NEXT,"fsync");memcpy(&next,&symbol,sizeof(next));return next(fd);
#endif
}
static int fail_linkat(int olddir,const char *old,int newdir,const char *name,int flags){int e=failure(newdir,"linkat");if(e){errno=e;return -1;}
#ifdef __APPLE__
    return linkat(olddir,old,newdir,name,flags);
#else
    int (*next)(int,const char *,int,const char *,int);void *symbol=dlsym(RTLD_NEXT,"linkat");memcpy(&next,&symbol,sizeof(next));return next(olddir,old,newdir,name,flags);
#endif
}
#ifdef __APPLE__
__attribute__((used)) static const struct {void *replacement,*original;} interpose[] __attribute__((section("__DATA,__interpose")))={
    {(void *)fail_write,(void *)write},{(void *)fail_fsync,(void *)fsync},{(void *)fail_linkat,(void *)linkat}};
#else
ssize_t write(int fd,const void *data,size_t size){return fail_write(fd,data,size);}
int fsync(int fd){return fail_fsync(fd);}
int linkat(int olddir,const char *old,int newdir,const char *name,int flags){return fail_linkat(olddir,old,newdir,name,flags);}
#endif
