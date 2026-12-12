#include "kernel/types.h"
#include "kernel/stat.h"
#include "kernel/fcntl.h"
#include "user/user.h"

// One short write fits in a single log transaction. Creation is a separate one.
static char payload[] = "crashlab-stage2-payload\n";

static void
fail(char *reason)
{
  printf("CL_FAIL %s\n", reason);
  exit(1);
}

int
main(int argc, char **argv)
{
  if(argc >= 2 && strcmp(argv[1], "run") == 0){
    if((argc != 4 && argc != 5) || crashctl(atoi(argv[2]), atoi(argv[3])) < 0)
      fail("arguments");
    int operations = argc == 5 ? atoi(argv[4]) : 3;
    if(operations != 0 && operations != 1 && operations != 3)
      fail("operations");
    if(operations == 0){
      printf("CL_DONE\n");
      exit(0);
    }
    int fd = open("clfile", O_CREATE | O_WRONLY);
    if(fd < 0) fail("create");
    if(operations == 3 && write(fd, payload, sizeof(payload)-1) != sizeof(payload)-1)
      fail("write");
    close(fd);
    printf("CL_DONE\n");
    exit(0);
  }
  if(argc >= 2 && strcmp(argv[1], "check") == 0){
    int full = argc == 3 && strcmp(argv[2], "full") == 0;
    int absent = argc == 3 && strcmp(argv[2], "absent") == 0;
    int empty = argc == 3 && strcmp(argv[2], "empty") == 0;
    struct stat st;
    int fd = open("clfile", O_RDONLY);
    if(fd < 0){
      if(full || empty) fail("missing-after-completion");
      printf("CL_PASS absent\n");
      exit(0);
    }
    if(absent) fail("unexpected-file");
    if(fstat(fd, &st) < 0 || st.type != T_FILE || st.nlink != 1)
      fail("inode");
    if(st.size == 0 && !full){
      printf("CL_PASS empty\n");
      exit(0);
    }
    if(empty) fail("expected-empty");
    char buf[sizeof(payload)];
    if(st.size != sizeof(payload)-1 || read(fd, buf, sizeof(buf)) != sizeof(payload)-1 ||
       memcmp(buf, payload, sizeof(payload)-1) != 0)
      fail("content");
    printf("CL_PASS full\n");
    exit(0);
  }
  fail("usage");
}
