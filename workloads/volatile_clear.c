/*
 * Test fixture for a single volatile clear in the temporary xv6 driver.
 * Single CPU, one serialized workload. cl_defer() is called BEFORE sending
 * any descriptors. The real VIRTIO_BLK_T_FLUSH remains unchanged. The
 * only way to empty this buffer is an actual flush call or a VM restart.
 * No knowledge of the selected matching rule, schedule or expected result.
 */
static struct buf cl_saved;
static int cl_next_block = -1;
static int cl_dirty;

void
cl_buffer_next(int block)
{
  if(cl_next_block != -1 || cl_dirty || block <= 0)
    panic("cache arm");
  cl_next_block = block;
}

static int
cl_defer(struct buf *b, int write)
{
  if(cl_dirty && b->blockno == cl_saved.blockno && b->dev == cl_saved.dev){
    if(write)
      panic("cache overwrite");
    memmove(b->data, cl_saved.data, BSIZE);
    return 1;
  }
  if(!write || cl_next_block < 0)
    return 0;
  if(b->blockno != cl_next_block || b->data[0] || b->data[1] || b->data[2] || b->data[3])
    panic("cache expected clear");
  cl_saved.dev = b->dev;
  cl_saved.blockno = b->blockno;
  memmove(cl_saved.data, b->data, BSIZE);
  cl_next_block = -1;
  cl_dirty = 1;
  cl_dump(&cl_saved, "BUF");
  return 1;
}

static void
cl_writeback(void)
{
  if(cl_dirty){
    cl_dirty = 0;
    virtio_disk_rw(&cl_saved, 1);
  }
}
