// Loaded into an app under test by macshot.py: keeps its windows invisible and in the background, draws each one
// into a PNG in light and in dark, then quits. An app may draw its own windows, so no screen recording permission.
#import <AppKit/AppKit.h>
#import <objc/runtime.h>

static NSString *out;

static void nothing(id s, SEL c, ...) {}
static void mute(SEL s) {
  Method m = class_getInstanceMethod(NSApplication.class, s);
  if (m) method_setImplementation(m, (IMP)nothing);
}
static void after(double s, dispatch_block_t b) {
  dispatch_after(dispatch_time(DISPATCH_TIME_NOW, (int64_t)(s * NSEC_PER_SEC)), dispatch_get_main_queue(), b);
}
static void quit(void) { printf("SNAP done\n"); fflush(stdout); _exit(0); }

static BOOL bar(NSWindow *w) { return [NSStringFromClass(w.class) containsString:@"StatusBar"]; }
// Windows are drawn as if the app were in front. Otherwise macOS greys out accent colours, and the picture shows a duller app.
static BOOL yes(id self, SEL s) { return YES; }
static void front(void) {
  for (NSString *s in @[@"isKeyWindow", @"isMainWindow", @"hasKeyAppearance", @"hasMainAppearance", @"_hasActiveAppearance"]) {
    Method m = class_getInstanceMethod(NSWindow.class, NSSelectorFromString(s));
    if (m) method_setImplementation(m, (IMP)yes);
  }
  Method m = class_getInstanceMethod(NSApplication.class, @selector(isActive));
  if (m) method_setImplementation(m, (IMP)yes);
}
static void hide(void) { for (NSWindow *w in NSApp.windows) if (!bar(w)) w.alphaValue = 0; }
static NSArray<NSWindow *> *shown(void) {
  NSMutableArray *a = [NSMutableArray array];
  for (NSWindow *w in NSApp.windows)
    if (w.isVisible && !bar(w) && w.frame.size.width > 40 && w.frame.size.height > 40) [a addObject:w];
  return a;
}
static NSView *find(NSView *v, Class k) {
  if (k && [v isKindOfClass:k]) return v;
  for (NSView *c in v.subviews) { NSView *f = find(c, k); if (f) return f; }
  return nil;
}

static void draw(NSWindow *w, int n, NSString *mode) {
  NSView *v = w.contentView.superview ?: w.contentView;
  [v layoutSubtreeIfNeeded];
  NSBitmapImageRep *r = [v bitmapImageRepForCachingDisplayInRect:v.bounds];
  [v cacheDisplayInRect:v.bounds toBitmapImageRep:r];
  // not written atomically: that needs a temporary folder the sandbox doesn't allow
  [[r representationUsingType:NSBitmapImageFileTypePNG properties:@{}]
      writeToFile:[out stringByAppendingFormat:@"/window-%d-%@.png", n, mode] options:0 error:nil];
  NSDictionary *d = @{@"window": @(n), @"mode": mode, @"title": w.title ?: @"", @"panel": @(!(w.styleMask & NSWindowStyleMaskTitled)), @"web": @(find(v, NSClassFromString(@"WKWebView")) != nil),
                      @"size": @[@((int)v.bounds.size.width), @((int)v.bounds.size.height)]};
  NSData *j = [NSJSONSerialization dataWithJSONObject:d options:0 error:nil];
  printf("SNAP %s\n", [[NSString alloc] initWithData:j encoding:NSUTF8StringEncoding].UTF8String);
  fflush(stdout);
}

static void shoot(void) {
  NSArray *ws = shown(), *modes = @[@"light", @"dark"];
  for (int i = 0; i < 2; i++) {
    NSString *m = modes[i];
    after(0.5 * i, ^{ NSApp.appearance = [NSAppearance appearanceNamed:i ? NSAppearanceNameDarkAqua : NSAppearanceNameAqua]; });
    after(0.5 * i + 0.4, ^{ int n = 0; for (NSWindow *w in ws) draw(w, ++n, m); });
  }
  after(1.1, ^{ quit(); });
}

// A menu-bar app has no window until its icon is clicked; now and then the first click comes too early.
static void openAndShoot(int tries) {
  hide();
  if (shown().count || tries == 0) { after(0.6, ^{ hide(); shoot(); }); return; }
  for (NSWindow *w in NSApp.windows) [(NSButton *)find(w.contentView, NSStatusBarButton.class) performClick:nil];
  after(0.6, ^{ openAndShoot(tries - 1); });
}

// Waits for the first window or menu-bar icon rather than a launch notice, which can come before we listen.
static void waitForApp(int tries) {
  after(0.1, ^{
    if (tries > 120) quit();
    if (!NSApp.isRunning || (!NSApp.windows.count && tries < 60)) { waitForApp(tries + 1); return; }
    [NSApp setActivationPolicy:NSApplicationActivationPolicyAccessory];
    hide();
    after(1.2, ^{ openAndShoot(4); });
  });
}

__attribute__((constructor)) static void start(void) {
  const char *o = getenv("LUMA_SNAP");
  if (!o) return;
  out = @(o);
  unsetenv("DYLD_INSERT_LIBRARIES");
  mute(@selector(activateIgnoringOtherApps:));
  mute(@selector(activate));
  front();
  [NSNotificationCenter.defaultCenter addObserverForName:NSApplicationDidUpdateNotification object:nil queue:nil
                                              usingBlock:^(NSNotification *x) { hide(); }];
  waitForApp(0);
}
