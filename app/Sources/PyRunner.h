#import <Foundation/Foundation.h>
NS_ASSUME_NONNULL_BEGIN
// Runs nxios.app.run() with NXAPP_JOB = job (a JSON file) on a thread of its own; done runs on the main queue (err: Python could not start)
void nxr_run(NSString *bundle, NSString *job, void (^done)(int rc, NSString *_Nullable err));
NS_ASSUME_NONNULL_END
