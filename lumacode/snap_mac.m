// Loaded into an app under test by macshot.py: keeps its windows invisible and in the background, draws each one
// into a PNG in light and in dark, then quits. An app may draw its own windows, so no screen recording permission.
// It can first click and type in them, and it lists their controls, by asking the app's own accessibility tree.
#import <AppKit/AppKit.h>
#import <objc/message.h>
#import <objc/runtime.h>
#import <dlfcn.h>

static NSString *out;
static NSArray<NSDictionary *> *actions;

static void nothing(id s, SEL c, ...) {}
static void mute(SEL s) {
  Method m = class_getInstanceMethod(NSApplication.class, s);
  if (m) method_setImplementation(m, (IMP)nothing);
}
static void after(double s, dispatch_block_t b) {
  // A timer, not the main queue: that stands still while a click's alert or modal panel is open.
  [NSRunLoop.mainRunLoop addTimer:[NSTimer timerWithTimeInterval:s repeats:NO block:^(NSTimer *t) { b(); }] forMode:NSRunLoopCommonModes];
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

static void say(const char *tag, NSDictionary *d) {
  NSData *j = [NSJSONSerialization dataWithJSONObject:d options:0 error:nil];
  printf("%s %s\n", tag, [[NSString alloc] initWithData:j encoding:NSUTF8StringEncoding].UTF8String);
  fflush(stdout);
}

static void draw(NSWindow *w, int n, NSString *mode) {
  NSView *v = w.contentView.superview ?: w.contentView;
  [v layoutSubtreeIfNeeded];
  NSBitmapImageRep *r = [v bitmapImageRepForCachingDisplayInRect:v.bounds];
  [v cacheDisplayInRect:v.bounds toBitmapImageRep:r];
  // not written atomically: that needs a temporary folder the sandbox doesn't allow
  [[r representationUsingType:NSBitmapImageFileTypePNG properties:@{}]
      writeToFile:[out stringByAppendingFormat:@"/window-%d-%@.png", n, mode] options:0 error:nil];
  NSDictionary *d = @{@"window": @(n), @"mode": mode, @"title": w.title.length || !actions.count ? w.title ?: @"" : w.isSheet ? @"sheet" : [w.className containsString:@"Popover"] ? @"popover" : @"", @"panel": @(!(w.styleMask & NSWindowStyleMaskTitled)), @"web": @(find(v, NSClassFromString(@"WKWebView")) != nil),
                      @"size": @[@((int)v.bounds.size.width), @((int)v.bounds.size.height)]};
  say("SNAP", d);
}


// SwiftUI's elements answer only some of the accessibility methods, and table rows only the old attribute names.
static id ask(id e, NSString *what) {
  SEL s = NSSelectorFromString([@"accessibility" stringByAppendingString:what]);
  if ([e respondsToSelector:s]) return ((id (*)(id, SEL))objc_msgSend)(e, s);
  NSString *old = [@"AX" stringByAppendingString:what];
  return [e respondsToSelector:@selector(accessibilityAttributeNames)] && [[e accessibilityAttributeNames] containsObject:old]
      ? [e accessibilityAttributeValue:old] : nil;
}
static NSString *str(id v) {
  if ([v isKindOfClass:NSAttributedString.class]) v = [v string];
  if ([v isKindOfClass:NSNumber.class]) v = [v stringValue];
  if (![v isKindOfClass:NSString.class]) return @"";
  // "9:30 AM" is written with a narrow space that nobody types
  for (NSString *space in @[@"\u202f", @"\u00a0", @"\u2009"]) v = [v stringByReplacingOccurrencesOfString:space withString:@" "];
  return [v stringByTrimmingCharactersInSet:NSCharacterSet.whitespaceAndNewlineCharacterSet];
}
static BOOL has(NSString *all, NSString *text, BOOL exact) { return [all rangeOfString:text options:exact ? 0 : NSCaseInsensitiveSearch].location != NSNotFound; }

@interface LumaItem : NSObject
@property id e;
@property NSWindow *w;
@property NSString *kind, *label, *value, *tip;
@property NSRect box;
@property BOOL off;
@end
@implementation LumaItem
@end

static NSString *kindOf(NSString *role, NSString *sub) {
  if ([sub isEqual:@"AXSecureTextField"]) return @"password";
  if ([sub isEqual:@"AXSwitch"]) return @"switch";
  if ([sub isEqual:@"AXTabButton"]) return @"tab";
  return @{@"AXButton": @"button", @"AXCheckBox": @"checkbox", @"AXRadioButton": @"radio", @"AXTextField": @"text", @"AXTextArea": @"text",
           @"AXComboBox": @"text", @"AXPopUpButton": @"menu", @"AXMenuButton": @"menu", @"AXSlider": @"slider", @"AXLink": @"link",
           @"AXIncrementor": @"stepper", @"AXDisclosureTriangle": @"disclosure", @"AXDateTimeArea": @"date", @"AXColorWell": @"color",
           @"AXStaticText": @"words", @"AXImage": @"words"}[role ?: @""];
}
// A date or time field of AppKit, also inside a SwiftUI DatePicker.
static NSDatePicker *dates(id e) {
  id v = [e isKindOfClass:NSCell.class] ? [e controlView] : e;
  return [v isKindOfClass:NSDatePicker.class] ? v : nil;
}
static BOOL hasDay(NSDatePicker *p) { return (p.datePickerElements & NSDatePickerElementFlagYearMonth) != 0; }
static BOOL hasTime(NSDatePicker *p) { return (p.datePickerElements & NSDatePickerElementFlagHourMinute) != 0; }
static NSDateFormatter *form(NSString *f) {
  NSDateFormatter *d = [NSDateFormatter new];
  d.locale = [NSLocale localeWithLocaleIdentifier:@"en_US_POSIX"]; d.dateFormat = f;
  return d;
}
static NSString *dated(NSDatePicker *p) {
  return [form(hasDay(p) && hasTime(p) ? @"yyyy-MM-dd HH:mm" : hasDay(p) ? @"yyyy-MM-dd" : @"HH:mm") stringFromDate:p.dateValue];
}
static NSString *setDate(NSDatePicker *p, NSString *text) {
  NSCalendar *c = NSCalendar.currentCalendar;
  NSCalendarUnit day = NSCalendarUnitYear | NSCalendarUnitMonth | NSCalendarUnitDay, hour = NSCalendarUnitHour | NSCalendarUnitMinute;
  for (NSString *f in @[@"yyyy-MM-dd HH:mm", @"yyyy-MM-dd'T'HH:mm", @"yyyy-MM-dd h:mm a", @"yyyy-MM-dd", @"MM/dd/yyyy", @"d MMMM yyyy", @"EEEE, d MMMM yyyy", @"MMMM d, yyyy", @"MMM d, yyyy", @"HH:mm", @"h:mm a"]) {
    NSDate *d = [form(f) dateFromString:text];
    if (!d) continue;
    BOOL gaveDay = [f containsString:@"y"], gaveTime = [f containsString:@"mm"];
    if ((gaveDay && !hasDay(p)) || (!gaveDay && !hasTime(p))) break;
    NSDateComponents *to = [c components:day | hour fromDate:p.dateValue], *from = [c components:day | hour fromDate:d];
    if (gaveDay) { to.year = from.year; to.month = from.month; to.day = from.day; }
    if (gaveTime && hasTime(p)) { to.hour = from.hour; to.minute = from.minute; }
    d = [c dateFromComponents:to];
    if ((p.minDate && [d compare:p.minDate] < 0) || (p.maxDate && [d compare:p.maxDate] > 0)) return [NSString stringWithFormat:@"the field doesn't allow %@", text];
    p.dateValue = d;
    [p sendAction:p.action to:p.target];
    return nil;
  }
  return hasDay(p) ? @"write a date as 2026-12-27" : @"write a time as 14:30";
}
static void walk(id e, NSWindow *w, NSMutableArray *into, int depth) {
  if (depth > 60 || (depth && [e isKindOfClass:NSWindow.class])) return;
  NSString *role = ask(e, @"Role"), *sub = ask(e, @"Subrole"), *kind = depth ? kindOf(role, sub) : nil;
  if ([role isEqual:@"AXScrollBar"] || [@[@"AXCloseButton", @"AXMinimizeButton", @"AXZoomButton", @"AXFullScreenButton"] containsObject:sub ?: @""]) return;
  NSArray *kids = ask(e, @"Children");
  if ([e isKindOfClass:NSTabView.class]) {  // its tabs give no role and no place
    NSRect f = [e accessibilityFrame];
    for (NSTabViewItem *t in [e tabViewItems]) {
      LumaItem *i = [LumaItem new];
      i.e = t; i.w = w; i.kind = @"tab"; i.label = str(t.label); i.value = t.tabState == NSSelectedTab ? @"1" : @"0";
      i.box = NSMakeRect(f.origin.x + into.count, NSMaxY(f) - 12, 1, 12);
      if ([e tabViewType] != NSNoTabsNoBorder) [into addObject:i];
    }
  }
  if (kind) {
    LumaItem *i = [LumaItem new];
    i.e = e; i.w = w; i.kind = kind; i.value = str(ask(e, @"Value"));
    if ([e respondsToSelector:@selector(accessibilityFrame)]) i.box = [e accessibilityFrame];
    i.off = [e respondsToSelector:@selector(isAccessibilityEnabled)] && ![e isAccessibilityEnabled];
    if ([e isKindOfClass:NSTextView.class]) i.off = ![e isEditable];  // it always says it isn't enabled
    NSString *l = @"";
    id title = ask(e, @"TitleUIElement");
    for (id v in @[ask(e, @"Label") ?: @"", ask(e, @"Title") ?: @"", ask(e, @"Description") ?: @"", (title ? ask(title, @"Value") : nil) ?: @"",
                   (title ? ask(title, @"Label") : nil) ?: @"", ask(e, @"PlaceholderValue") ?: @"", ask(e, @"Help") ?: @""])
      if (!l.length) l = str(v);
    for (id k in l.length || [kind isEqual:@"words"] ? @[] : kids) if (!l.length) l = str(ask(k, @"Value"));
    NSDatePicker *p = [kind isEqual:@"date"] ? dates(e) : nil;
    if (p) {
      i.value = dated(p);
      if (!l.length || l.doubleValue) l = hasDay(p) ? @"Date" : @"Time";  // without a label its value came up, a bare number
    }
    i.label = l;
    i.tip = str(ask(e, @"Help"));
    if (i.box.size.width > 0 && i.box.size.height > 0) [into addObject:i];
    if (![kind isEqual:@"stepper"]) return;
    NSUInteger from = into.count;
    for (id k in kids) walk(k, w, into, depth + 1);
    for (NSUInteger n = from; n < into.count; n++) {  // its two arrows have no names of their own
      LumaItem *a = into[n];
      a.label = [NSString stringWithFormat:@"%@ %@", l, NSMidY(a.box) > NSMidY(i.box) ? @"up" : @"down"];
      a.off = i.off;
    }
    return;
  }
  for (id k in kids) walk(k, w, into, depth + 1);
}
// Everything in the windows, window by window, top to bottom and left to right.
static NSArray<LumaItem *> *everything(BOOL words) {
  NSMutableArray *all = [NSMutableArray array];
  for (NSWindow *w in shown()) {
    NSMutableArray<LumaItem *> *a = [NSMutableArray array];
    walk(w, w, a, 0);
    [a filterUsingPredicate:[NSPredicate predicateWithBlock:^BOOL(LumaItem *i, id x) { return [i.kind isEqual:@"words"] == words; }]];
    [a sortUsingComparator:^(LumaItem *x, LumaItem *y) { return [@(NSMidY(y.box)) compare:@(NSMidY(x.box))]; }];
    for (NSUInteger s = 0, e; s < a.count; s = e) {  // one line is what sits within 10 points of its first control
      for (e = s + 1; e < a.count && NSMidY(a[s].box) - NSMidY(a[e].box) < 10; e++);
      NSArray *line = [[a subarrayWithRange:NSMakeRange(s, e - s)] sortedArrayUsingComparator:^(LumaItem *x, LumaItem *y) { return [@(x.box.origin.x) compare:@(y.box.origin.x)]; }];
      [all addObjectsFromArray:line];
    }
  }
  return all;
}
// SwiftUI builds its accessibility tree only once an assistive app shows up, and this attribute is how one says hello.
static void wake(void) {
  @try { [NSApp accessibilitySetValue:@YES forAttribute:@"AXEnhancedUserInterface"]; } @catch (id x) {}
}
static void list(void) {
  int n = 0;
  for (LumaItem *i in everything(NO))
    if (++n <= 60) say("CONTROL", @{@"n": @(n), @"kind": i.kind, @"label": i.label, @"value": i.value, @"tip": i.tip ?: @"", @"off": @(i.off)});
}

static LumaItem *match(NSArray<LumaItem *> *all, NSString *name) {
  for (LumaItem *i in all) if ([i.label isEqual:name] || ([i.kind isEqual:@"words"] && [i.value isEqual:name])) return i;
  NSMutableArray *starts = [NSMutableArray array];
  for (LumaItem *i in all) {
    NSString *l = i.label.length || ![i.kind isEqual:@"words"] ? i.label : i.value;
    if ([l caseInsensitiveCompare:name] == NSOrderedSame) return i;
    if (name.length && [l.lowercaseString hasPrefix:name.lowercaseString]) [starts addObject:i];
  }
  if (starts.count == 1) return starts[0];
  for (LumaItem *i in all) if (i.tip.length && [i.tip caseInsensitiveCompare:name] == NSOrderedSame) return i;  // an icon can have a name of its own, "Selected"
  return nil;
}
// With a sheet or an alert open, nothing behind it can be used.
static BOOL behind(LumaItem *i) {
  NSWindow *m = NSApp.modalWindow;
  return i.w.attachedSheet || (m && i.w != m && i.w.sheetParent != m);
}
static LumaItem *pick(id which, BOOL typing, NSString **err) {
  NSArray<LumaItem *> *all = everything(NO);
  LumaItem *i = nil;
  if ([which isKindOfClass:NSNumber.class]) {
    NSInteger n = [which integerValue];
    if (n >= 1 && n <= (NSInteger)all.count) i = all[n - 1];
    else *err = [NSString stringWithFormat:@"no control %@. There are %lu.", which, all.count];
  } else {
    // the same label behind an open sheet or alert isn't the one that's meant
    NSPredicate *free = [NSPredicate predicateWithBlock:^BOOL(LumaItem *x, id b) { return !behind(x); }];
    NSPredicate *field = [NSPredicate predicateWithBlock:^BOOL(LumaItem *x, id b) { return [@[@"text", @"password", @"menu"] containsObject:x.kind] || [x.kind isEqual:@"date"]; }];
    NSArray *some = typing ? [all filteredArrayUsingPredicate:field] : all;
    i = match([some filteredArrayUsingPredicate:free], str(which)) ?: match(some, str(which));
    // a list row or a tappable text is no control, but it can be clicked
    if (!i && !typing) i = match([everything(YES) filteredArrayUsingPredicate:free], str(which));
    // a field with no name of its own, by its number as a word
    if (!i && typing && [str(which) rangeOfString:@"^[0-9]+$" options:NSRegularExpressionSearch].length) return pick(@([str(which) integerValue]), typing, err);
    if (!i) {
      NSMutableArray *names = [NSMutableArray array];
      for (LumaItem *x in some) if (x.label.length && names.count < 60) [names addObject:x.tip.length && ![x.tip isEqual:x.label] ? [NSString stringWithFormat:@"%@ (%@)", x.label, x.tip] : x.label];
      *err = [NSString stringWithFormat:@"no %@ \"%@\". There are: %@", typing ? @"field" : @"control", which, names.count ? [names componentsJoinedByString:@", "] : @"none"];
    }
  }
  if (i.off) *err = [NSString stringWithFormat:@"\"%@\" is disabled", i.label];
  else if (i && behind(i)) *err = [NSString stringWithFormat:@"\"%@\" is behind an open %@", i.label, i.w.attachedSheet ? @"sheet" : @"alert"];
  return *err ? nil : i;
}

static void mouse(LumaItem *i) {
  NSPoint p = [i.w convertPointFromScreen:NSMakePoint(NSMidX(i.box), NSMidY(i.box))];
  NSEvent *(^ev)(NSEventType) = ^(NSEventType t) {
    return [NSEvent mouseEventWithType:t location:p modifierFlags:0 timestamp:NSProcessInfo.processInfo.systemUptime
                          windowNumber:i.w.windowNumber context:nil eventNumber:0 clickCount:1 pressure:1];
  };
  // Straight to the view, as a window in the background keeps the first click for itself. The release goes into the
  // queue first: lists and AppKit controls wait for it inside their mouse down, and other views get it a moment later.
  NSView *v = [(i.w.contentView.superview ?: i.w.contentView) hitTest:p];
  [NSApp postEvent:ev(NSEventTypeLeftMouseUp) atStart:YES];
  [v mouseDown:ev(NSEventTypeLeftMouseDown)];
  NSEvent *up = [NSApp nextEventMatchingMask:NSEventMaskLeftMouseUp untilDate:nil inMode:NSDefaultRunLoopMode dequeue:YES];
  if (up) after(0.05, ^{ [v mouseUp:ev(NSEventTypeLeftMouseUp)]; });  // a new one: SwiftUI ignores a tap that ends before it began
}
static NSString *click(id which) {
  NSString *err = nil;
  LumaItem *i = pick(which, NO, &err);
  if (!i) return err;
  if ([i.kind isEqual:@"menu"]) return [NSString stringWithFormat:@"\"%@\" opens a menu, which isn't shown here. Choose from it with {\"fill\": \"%@\", \"text\": \"the choice\"}", i.label, i.label];
  if ([i.e isKindOfClass:NSTabViewItem.class]) { [[i.e tabView] selectTabViewItem:i.e]; return nil; }
  BOOL arrow = [ask(i.e, @"Subrole") hasSuffix:@"crementArrow"];  // it does press, and says it didn't
  if (arrow) [i.e accessibilityPerformPress];
  else if ([i.e isKindOfClass:NSSwitch.class]) [i.e performClick:nil];  // a mouse click only ever turns it on
  else if ([i.kind isEqual:@"words"] || ![i.e respondsToSelector:@selector(accessibilityPerformPress)] || ![i.e accessibilityPerformPress]) mouse(i);
  return nil;
}
static NSString *choose(LumaItem *i, id v, NSString *text) {
  if (![v isKindOfClass:NSPopUpButton.class]) return [NSString stringWithFormat:@"the choices of \"%@\" can't be reached", i.label];
  NSMenu *m = [v menu];
  if ([m.delegate respondsToSelector:@selector(menuNeedsUpdate:)]) [m.delegate menuNeedsUpdate:m];
  SEL show = NSSelectorFromString(@"popUpButtonCell:willShowMenu:");  // where SwiftUI fills a Menu
  if (!m.numberOfItems && [m.delegate respondsToSelector:show]) ((void (*)(id, SEL, id, id))objc_msgSend)(m.delegate, show, [v cell], m);
  NSInteger n = [m indexOfItemWithTitle:text];
  if (n < 0) return [NSString stringWithFormat:@"no choice \"%@\". There are: %@", text, [[m.itemArray valueForKey:@"title"] componentsJoinedByString:@", "]];
  [m performActionForItemAtIndex:n];
  return nil;
}
static NSString *fill(id which, NSString *text) {
  NSString *err = nil;
  LumaItem *i = pick(which, YES, &err);
  if (!i) return err;
  id v = [i.e isKindOfClass:NSCell.class] ? [i.e controlView] : i.e;
  if ([i.kind isEqual:@"menu"]) return choose(i, v, text);
  if (dates(i.e)) return setDate(dates(i.e), text);
  if (![@[@"text", @"password"] containsObject:i.kind]) return [NSString stringWithFormat:@"\"%@\" is a %@, not a text field", i.label, i.kind];
  if ([v isKindOfClass:NSView.class]) [i.w makeFirstResponder:v]; else mouse(i);
  NSTextView *t = (NSTextView *)i.w.firstResponder;
  if (![t isKindOfClass:NSTextView.class] || !t.isEditable) return [NSString stringWithFormat:@"\"%@\" doesn't take typing", i.label];
  [t selectAll:nil];
  if (text.length) [t insertText:text replacementRange:t.selectedRange]; else [t deleteBackward:nil];
  return nil;
}

static NSWindow *target(void) {
  NSWindow *w = nil;
  for (NSWindow *x in shown()) if (!w || x.isSheet || x == NSApp.modalWindow) w = x;
  return w;
}
static NSString *press(NSString *combo) {
  NSDictionary *named = @{@"enter": @[@"\r", @36], @"return": @[@"\r", @36], @"tab": @[@"\t", @48], @"escape": @[@"\x1b", @53], @"space": @[@" ", @49], @"backspace": @[@"\x7f", @51],
                          @"arrowleft": @[@"\uF702", @123], @"arrowright": @[@"\uF703", @124], @"arrowdown": @[@"\uF701", @125], @"arrowup": @[@"\uF700", @126]};
  NSDictionary *mods = @{@"cmd": @(NSEventModifierFlagCommand), @"shift": @(NSEventModifierFlagShift), @"alt": @(NSEventModifierFlagOption), @"option": @(NSEventModifierFlagOption), @"ctrl": @(NSEventModifierFlagControl)};
  NSArray<NSString *> *parts = [combo.lowercaseString componentsSeparatedByString:@"+"];
  NSUInteger flags = 0;
  for (NSUInteger n = 0; n + 1 < parts.count; n++) {
    if (!mods[parts[n]]) return [NSString stringWithFormat:@"no key \"%@\". Before the + there can be: cmd, shift, alt, ctrl", combo];
    flags |= [mods[parts[n]] unsignedIntegerValue];
  }
  NSString *k = parts.lastObject, *arrow = [@"arrow" stringByAppendingString:k];
  NSArray *key = named[k] ?: named[arrow];
  // the place of each character in this string is its key code
  NSUInteger code = k.length == 1 ? [@"asdfhgzxcv§bqweryt123465=97-80]ou[ip\rlj'k;\\,/nm." rangeOfString:k].location : NSNotFound;
  if (!key && code == NSNotFound) return [NSString stringWithFormat:@"no key \"%@\". There are: Enter, Tab, Escape, Space, Backspace, ArrowUp, ArrowDown, ArrowLeft, ArrowRight, and characters, with cmd+, shift+, alt+ or ctrl+ before them", combo];
  if ([key[1] intValue] >= 123) flags |= NSEventModifierFlagFunction | NSEventModifierFlagNumericPad;
  NSString *plain = key ? key[0] : k, *typed = flags & NSEventModifierFlagShift ? plain.uppercaseString : plain;
  NSWindow *w = target();
  NSEvent *(^ev)(NSEventType) = ^(NSEventType t) {
    return [NSEvent keyEventWithType:t location:NSZeroPoint modifierFlags:flags timestamp:NSProcessInfo.processInfo.systemUptime windowNumber:w.windowNumber
                             context:nil characters:typed charactersIgnoringModifiers:typed isARepeat:NO keyCode:key ? [key[1] intValue] : code];
  };
  NSEvent *down = ev(NSEventTypeKeyDown);
  if (flags & NSEventModifierFlagCommand && ([NSApp.mainMenu performKeyEquivalent:down] || [w performKeyEquivalent:down])) return nil;
  [w sendEvent:down];  // the app itself would drop them, as macOS doesn't count it as the one being typed in
  [w sendEvent:ev(NSEventTypeKeyUp)];
  return nil;
}

static BOOL sees(NSString *text, BOOL exact) {  // exact for what must be gone: "0 of 0 done" isn't the heading "Done"
  for (NSWindow *w in shown()) if (has(str(w.title), text, exact)) return YES;
  for (LumaItem *i in [everything(YES) arrayByAddingObjectsFromArray:everything(NO)])
    if (has(i.label, text, exact) || (![i.kind isEqual:@"password"] && has(i.value, text, exact))) return YES;
  return NO;
}

static void step(int n);
static void shoot(void);
static void done(int n, NSString *err) {
  say("STEP", err ? @{@"i": @(n), @"ok": @NO, @"error": err} : @{@"i": @(n), @"ok": @YES});
  if (err || n + 1 == (int)actions.count) after(0.6, ^{ hide(); shoot(); }); else step(n + 1);
}
static void await(int n, NSString *text, int tries) {
  if (sees(text, NO)) { done(n, nil); return; }
  if (!tries) { done(n, [NSString stringWithFormat:@"\"%@\" didn't show up within 3 s", text]); return; }
  after(0.2, ^{ await(n, text, tries - 1); });
}
static void awaitGone(int n, NSString *text, int tries) {
  if (!sees(text, YES)) { done(n, nil); return; }
  if (!tries) { done(n, [NSString stringWithFormat:@"\"%@\" was still showing after 3 s", text]); return; }
  after(0.2, ^{ awaitGone(n, text, tries - 1); });
}
static void step(int n) {
  NSDictionary *a = actions[n];
  say("STEP", @{@"i": @(n), @"doing": @YES});
  if (a[@"expect_text"]) { await(n, str(a[@"expect_text"]), 15); return; }
  if (a[@"expect_gone"]) { awaitGone(n, str(a[@"expect_gone"]), 15); return; }
  if (a[@"wait_ms"]) { after([a[@"wait_ms"] doubleValue] / 1000, ^{ done(n, nil); }); return; }
  // set before acting, as a click that opens an alert may not come back until it's closed
  __block NSString *err = nil;
  after(0.25, ^{ done(n, err); });
  if (a[@"click"]) err = click(a[@"click"]);
  else if (a[@"expect_disabled"]) {
    pick(a[@"expect_disabled"], NO, &err);
    err = !err ? [NSString stringWithFormat:@"\"%@\" isn't disabled", a[@"expect_disabled"]] : [err hasSuffix:@" is disabled"] ? nil : err;
  }
  else if (a[@"fill"]) err = fill(a[@"fill"], [a[@"text"] description] ?: @"");
  else if (a[@"press"]) err = press([a[@"press"] description]);
  else err = [NSString stringWithFormat:@"no action \"%@\". There are: click, fill (with text), press, wait_ms, expect_text, expect_gone, expect_disabled", [a.allKeys componentsJoinedByString:@", "]];
}

// New windows start out invisible too, keys go to the front window though the app isn't active, and none of them beeps.
static void (*order)(id, SEL, NSWindowOrderingMode, NSInteger);
static void orderHidden(NSWindow *w, SEL s, NSWindowOrderingMode m, NSInteger r) { if (!bar(w)) w.alphaValue = 0; order(w, s, m, r); }
static id key(id self, SEL s) { return target(); }
static void background(void) {
  Method m = class_getInstanceMethod(NSWindow.class, @selector(orderWindow:relativeTo:));
  order = (void *)method_setImplementation(m, (IMP)orderHidden);
  method_setImplementation(class_getInstanceMethod(NSApplication.class, @selector(keyWindow)), (IMP)key);
  method_setImplementation(class_getInstanceMethod(NSApplication.class, @selector(mainWindow)), (IMP)key);
  method_setImplementation(class_getInstanceMethod(NSResponder.class, @selector(noResponderFor:)), (IMP)nothing);
}

static void shoot(void) {
  NSArray *ws = shown(), *modes = @[@"light", @"dark"];
  for (int i = 0; i < 2; i++) {
    NSString *m = modes[i];
    after(0.5 * i, ^{ NSApp.appearance = [NSAppearance appearanceNamed:i ? NSAppearanceNameDarkAqua : NSAppearanceNameAqua]; });
    after(0.5 * i + 0.4, ^{ int n = 0; for (NSWindow *w in ws) draw(w, ++n, m); });
  }
  after(1.0, ^{ wake(); });
  after(1.3, ^{ list(); quit(); });
}

// A menu-bar app has no window until its icon is clicked; now and then the first click comes too early.
static void openAndShoot(int tries) {
  hide();
  if (shown().count && actions.count) { wake(); after(0.6, ^{ hide(); step(0); }); return; }
  if (shown().count || tries == 0) { after(0.6, ^{ hide(); shoot(); }); return; }
  for (NSWindow *w in NSApp.windows) [(NSButton *)find(w.contentView, NSStatusBarButton.class) performClick:nil];
  after(0.6, ^{ openAndShoot(tries - 1); });
}

// Password AutoFill asks for a list from another process, which the sandbox refuses, and asks again at once, without end: tens of
// thousands of tries that can freeze the app until the time limit. Nobody fills in passwords here, so it never asks.
static void noList(id me, SEL c, id x) {}
static void noAutoFill(void) {
  dlopen("/System/Library/PrivateFrameworks/SafariPlatformSupport.framework/SafariPlatformSupport", RTLD_LAZY);
  Method m = class_getInstanceMethod(NSClassFromString(@"SPSafariPlatformSupport"), NSSelectorFromString(@"_setUpCompletionListViewControllerWithSetUpCompletionListViewController:"));
  if (m) method_setImplementation(m, (IMP)noList);
}

// Waits for the first window or menu-bar icon rather than a launch notice, which can come before we listen.
static void waitForApp(int tries) {
  after(0.1, ^{
    if (tries > 120) quit();
    if (!NSApp.isRunning || (!NSApp.windows.count && tries < 60)) { waitForApp(tries + 1); return; }
    [NSApp setActivationPolicy:NSApplicationActivationPolicyAccessory];
    if (actions.count) noAutoFill();
    hide();
    after(1.2, ^{ openAndShoot(4); });
  });
}

__attribute__((constructor)) static void start(void) {
  const char *o = getenv("LUMA_SNAP");
  if (!o) return;
  out = @(o);
  const char *acts = getenv("LUMA_ACTIONS");
  if (acts) actions = [NSJSONSerialization JSONObjectWithData:[@(acts) dataUsingEncoding:NSUTF8StringEncoding] options:0 error:nil];
  unsetenv("DYLD_INSERT_LIBRARIES");
  mute(@selector(activateIgnoringOtherApps:));
  mute(@selector(activate));
  front();
  if (actions.count) background();
  [NSNotificationCenter.defaultCenter addObserverForName:NSApplicationDidUpdateNotification object:nil queue:nil
                                              usingBlock:^(NSNotification *x) { hide(); }];
  waitForApp(0);
}
