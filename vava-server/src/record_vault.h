#ifndef VAVA_RECORD_VAULT_H
#define VAVA_RECORD_VAULT_H
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
struct record_vault;
struct vault_writer;
struct vault_reader;
struct record_vault *record_vault_open(const char *state);
void record_vault_close(struct record_vault *);
bool record_vault_configured(struct record_vault *);
/* Only an encrypted private key and its public key are persisted. */
int record_vault_setup(struct record_vault *,const char *password);
int record_vault_unlock(struct record_vault *,const char *token,const char *password);
bool record_vault_unlocked(struct record_vault *,const char *token);
void record_vault_lock_all(struct record_vault *);
void record_vault_lock(struct record_vault *,const char *token);
struct vault_writer *record_vault_writer(struct record_vault *,int fd,bool encrypted);
bool record_vault_write(struct vault_writer *,const void *,size_t);
bool record_vault_finish(struct vault_writer *,uint64_t *bytes);
void record_vault_abort(struct vault_writer *);
struct vault_reader *record_vault_reader(struct record_vault *,const char *token,int fd,bool encrypted,uint64_t bytes);
int record_vault_read(struct vault_reader *,uint64_t offset,void *,size_t);
void record_vault_reader_close(struct vault_reader *);
#endif
