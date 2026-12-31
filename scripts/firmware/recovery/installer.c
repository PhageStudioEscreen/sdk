/* Included only in the separately built, keyed O2 recovery. */
#include <sys/reboot.h>
#include <linux/reboot.h>
#include <sys/syscall.h>
#include <sys/wait.h>

static void rescue(void)
{
    screen_show("STOPPED");
    sync();
    sleep(10);
    syscall(SYS_reboot, LINUX_REBOOT_MAGIC1, LINUX_REBOOT_MAGIC2, LINUX_REBOOT_CMD_RESTART2, "loader");
    for (;;) pause();
}

static void installer(void)
{
    int fds[2], status;
    if (pipe(fds)) rescue();
    pid_t child = fork();
    if (!child) {
        close(fds[0]);
        if (dup2(fds[1], 1)<0) _exit(2);
        close(fds[1]);
        execl("/usr/bin/python3.11", "python3.11", "-ISB", "/ota/install.py", NULL);
        _exit(3);
    }
    if (child<0) rescue();
    close(fds[1]);
    FILE *stream=fdopen(fds[0],"r");
    if (!stream) rescue();
    char state[64];
    while (fgets(state,sizeof(state),stream)) {
        state[strcspn(state,"\r\n")]=0;
        dprintf(2,"ESCREEN_OTA: %s\n",state);
        screen_show(state);
    }
    fclose(stream);
    if (waitpid(child,&status,0)!=child || !WIFEXITED(status) || WEXITSTATUS(status)) rescue();
    sync();
    reboot(RB_AUTOBOOT);
    rescue();
}
