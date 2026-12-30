// Lançador nativo do ATS Mini Control.
// Pede a permissão de microfone em nome do app (para o macOS registrar
// "ATS Mini Control" em Privacidade › Microfone) e roda o ats_gui.py como
// processo filho, que herda a permissão.
#import <AVFoundation/AVFoundation.h>
#import <Foundation/Foundation.h>
#include <spawn.h>
#include <sys/wait.h>

extern char **environ;

static const char *status_name(AVAuthorizationStatus s) {
    switch (s) {
        case AVAuthorizationStatusAuthorized: return "autorizado";
        case AVAuthorizationStatusDenied: return "negado";
        case AVAuthorizationStatusRestricted: return "restrito";
        default: return "não decidido";
    }
}

int main(int argc, const char *argv[]) {
    @autoreleasepool {
        NSString *home = NSHomeDirectory();
        NSString *log = [home stringByAppendingPathComponent:@"Library/Logs/ATSMiniControl.log"];
        freopen(log.fileSystemRepresentation, "a", stdout);
        freopen(log.fileSystemRepresentation, "a", stderr);
        setvbuf(stderr, NULL, _IONBF, 0);
        NSString *rt = [home stringByAppendingPathComponent:@"Library/Application Support/ATS Mini Control"];
        const char *py = argc > 2 ? argv[1] : [rt stringByAppendingPathComponent:@".venv/bin/python"].fileSystemRepresentation;
        const char *script = argc > 2 ? argv[2] : [rt stringByAppendingPathComponent:@"ats_gui.py"].fileSystemRepresentation;
        AVAuthorizationStatus st = [AVCaptureDevice authorizationStatusForMediaType:AVMediaTypeAudio];
        if (st == AVAuthorizationStatusNotDetermined) {
            dispatch_semaphore_t sem = dispatch_semaphore_create(0);
            [AVCaptureDevice requestAccessForMediaType:AVMediaTypeAudio
                                     completionHandler:^(BOOL granted) { dispatch_semaphore_signal(sem); }];
            dispatch_semaphore_wait(sem, dispatch_time(DISPATCH_TIME_NOW, 120 * NSEC_PER_SEC));
            st = [AVCaptureDevice authorizationStatusForMediaType:AVMediaTypeAudio];
        }
        fprintf(stderr, "[launcher] microfone: %s\n", status_name(st));

        pid_t pid;
        char *args[] = {(char *)py, (char *)script, NULL};
        int rc = posix_spawn(&pid, py, NULL, NULL, args, environ);
        if (rc != 0) {
            fprintf(stderr, "[launcher] falha ao iniciar o Python: %s\n", strerror(rc));
            return 1;
        }
        int status = 0;
        waitpid(pid, &status, 0);
        return WIFEXITED(status) ? WEXITSTATUS(status) : 1;
    }
}
