#include "kernel/types.h"
#include "kernel/stat.h"
#include "kernel/fcntl.h"
#include "user/user.h"

// Scripted workload for the write-barrier lab, run by grade.py.
//   wlrun SCRIPT[+SCRIPT...]
// Each SCRIPT runs in its own process, so scripts joined by '+' overlap and
// the log may merge their operations into one transaction.
// SCRIPT = comma separated operations, fields separated by ':'
//   c:P        create empty file P
//   w:P:N:S    overwrite P from offset 0 with N pattern bytes (seed S)
//   a:P:N:S    append N pattern bytes to P
//   t:P        truncate P to zero length
//   u:P        unlink file or empty directory P
//   m:P        mkdir P
//   l:P:Q      hard link Q -> P

static char big[32768];
static char scratch[512];

static char *
field(char **cursor)
{
  char *start = *cursor, *p = start;
  if(start == 0)
    return 0;
  while(*p && *p != ':')
    p++;
  if(*p){
    *p = 0;
    *cursor = p + 1;
  } else
    *cursor = 0;
  return start;
}

static void
fill(int n, int seed)
{
  for(int j = 0; j < n; j++)
    big[j] = (char)(seed * 37 + j * 11 + (j >> 8) * 5 + 1);
}

static int
run(char *op)
{
  char *cursor = op;
  char *kind = field(&cursor), *path = field(&cursor);
  char *a = field(&cursor), *b = field(&cursor);
  int fd, r, n;

  if(kind == 0 || path == 0 || kind[1] != 0)
    return -100;
  switch(kind[0]){
  case 'c':
    if((fd = open(path, O_CREATE | O_WRONLY)) < 0)
      return -1;
    close(fd);
    return 0;
  case 'w':
  case 'a':
    if(a == 0 || b == 0 || (n = atoi(a)) < 0 || n > sizeof(big))
      return -100;
    if((fd = open(path, O_RDWR)) < 0)
      return -1;
    if(kind[0] == 'a')
      while(read(fd, scratch, sizeof(scratch)) > 0)
        ;
    fill(n, atoi(b));
    r = write(fd, big, n);
    close(fd);
    return r == n ? 0 : -2;
  case 't':
    if((fd = open(path, O_WRONLY | O_TRUNC)) < 0)
      return -1;
    close(fd);
    return 0;
  case 'u':
    return unlink(path);
  case 'm':
    return mkdir(path);
  case 'l':
    if(a == 0)
      return -100;
    return link(path, a);
  }
  return -100;
}

static int
script(char *p)
{
  int failed = 0;
  while(p && *p){
    char *next = strchr(p, ',');
    if(next)
      *next++ = 0;
    if(run(p) != 0)
      failed = 1;
    p = next;
  }
  return failed;
}

int
main(int argc, char **argv)
{
  int failed = 0, status, children = 0;

  for(char *p = argc > 1 ? argv[1] : 0; p; children++){
    char *next = strchr(p, '+');
    if(next)
      *next++ = 0;
    int pid = fork();
    if(pid < 0){
      failed = 1;
      break;
    }
    if(pid == 0)
      exit(script(p));
    p = next;
  }
  while(children-- > 0)
    if(wait(&status) < 0 || status != 0)
      failed = 1;
  printf("WL_DONE %d\n", failed);
  exit(failed);
}
