#pragma once

#import <Foundation/Foundation.h>
#include <sys/file.h>
#include <sys/stat.h>
#include <unistd.h>

/* The app supplies only a profile and a Boolean. All writable names come from the built-in policy. */
static NSDictionary *yg_perf_policy(void) {
    static const unsigned char bytes[] = {
#embed "a10_perf_policy.json"
    };
    NSData *data = [NSData dataWithBytes:bytes length:sizeof(bytes)];
    return [NSJSONSerialization JSONObjectWithData:data options:0 error:NULL];
}

static NSDictionary *yg_perf_state(NSString *path) {
    NSData *data = [NSData dataWithContentsOfFile:path];
    id json = data ? [NSJSONSerialization JSONObjectWithData:data options:0 error:NULL] : nil;
    return [json isKindOfClass:NSDictionary.class] ? json : nil;
}

static NSMutableDictionary *yg_perf_plist(NSData *data) {
    if (!data) return nil;
    id value = [NSPropertyListSerialization propertyListWithData:data options:NSPropertyListMutableContainers
                                                          format:NULL error:NULL];
    return [value isKindOfClass:NSMutableDictionary.class] ? value : nil;
}

static BOOL yg_perf_matches(NSDictionary *job, NSString *label, NSString *program) {
    id args = job[@"ProgramArguments"];
    id executable = job[@"Program"] ?: ([args isKindOfClass:NSArray.class] ? [args firstObject] : nil);
    if (![label isEqual:job[@"Label"]]) return NO;
    if ([program isEqual:executable]) return YES;
    /* iOS 18.7.12 (22H390) shares the spotlightknowledged binary for the updater job. */
    if ([label isEqual:@"com.apple.spotlightknowledged.updater"] &&
        [@"/System/Library/Frameworks/CoreSpotlight.framework/spotlightknowledged" isEqual:executable]) {
        return YES;
    }
    /* Allow Cryptex vs non-Cryptex system paths for the exact same daemon binary name. */
    if ([executable isKindOfClass:NSString.class] && [program isKindOfClass:NSString.class]) {
        NSString *exeStr = (NSString *)executable;
        BOOL sysExe = [exeStr hasPrefix:@"/System/"] || [exeStr hasPrefix:@"/usr/"];
        BOOL sysProg = [program hasPrefix:@"/System/"] || [program hasPrefix:@"/usr/"];
        if (sysExe && sysProg && [exeStr.lastPathComponent isEqualToString:program.lastPathComponent]) {
            return YES;
        }
    }
    return NO;
}

static BOOL yg_perf_cap(NSDictionary *limits, NSMutableDictionary *plist, BOOL plus) {
    NSDictionary *version = plist[@"Version4"];
    if (![version isKindOfClass:NSDictionary.class]) return NO;
    for (NSString *section in limits) {
        NSDictionary *group = version[section];
        if (!group) continue;
        if (![group isKindOfClass:NSDictionary.class]) return NO;
        NSDictionary *overrides = group[@"Override"];
        if (!overrides) continue;
        if (![overrides isKindOfClass:NSDictionary.class]) return NO;
        for (NSString *label in limits[section]) {
            NSMutableDictionary *entry = overrides[label];
            if (![entry isKindOfClass:NSMutableDictionary.class]) continue;
            NSArray *pair = limits[section][label];
            for (NSString *key in @[@"ActiveHardMemoryLimit", @"ActiveSoftMemoryLimit",
                                    @"WidgetRenderer_PrioritizedRenderingSoftMemoryLimit",
                                    @"WidgetRenderer_HighMemorySoftMemoryLimit",
                                    @"InactiveHardMemoryLimit", @"InactiveSoftMemoryLimit"]) {
                NSNumber *value = entry[key];
                NSNumber *limit = pair[(plus ? 2 : 0) + [key hasPrefix:@"Inactive"]];
                if ([value isKindOfClass:NSNumber.class] && value.integerValue > limit.integerValue)
                    entry[key] = limit;
            }
        }
    }
    return YES;
}

static BOOL yg_perf_regular(NSString *path, BOOL *exists) {
    struct stat st;
    *exists = lstat(path.fileSystemRepresentation, &st) == 0;
    return *exists ? S_ISREG(st.st_mode) : errno == ENOENT;
}

typedef BOOL (^YGPerfWriter)(NSData *, NSString *);

static NSString *yg_perf_transaction(NSString *folder, NSString *manifest, NSString *board,
                                     NSString *profile, BOOL blur, YGPerfWriter writeFile) {
    NSDictionary *models = @{@"d111ap": @"D111", @"d11ap": @"D11", @"d101ap": @"D101", @"d10ap": @"D10"};
    if (!models[board] || ![@[@"balanced", @"ultra", @"stock"] containsObject:profile])
        return @"Unsupported A10 profile or board.";
    BOOL enabled = ![profile isEqual:@"stock"];
    BOOL exists = NO;
    if (!yg_perf_regular(manifest, &exists)) return @"Invalid A10 state file.";
    NSDictionary *previous = yg_perf_state(manifest);
    if (exists && (!previous || ![previous[@"disabled_daemons"] isKindOfClass:NSArray.class] ||
                   ![previous[@"jetsam"] isKindOfClass:NSDictionary.class]))
        return @"Cannot read the A10 restore record.";

    NSDictionary *policy = yg_perf_policy();
    if (!policy[@"limits_mb"] || !policy[@"balanced"] || !policy[@"ultra"]) return @"Missing A10 policy.";
    NSMutableDictionary *originals = [NSMutableDictionary dictionary];
    NSMutableDictionary *changes = [NSMutableDictionary dictionary];
    NSMutableDictionary *backups = [NSMutableDictionary dictionary];
    NSMutableArray *disabled = [NSMutableArray array];
    NSMutableArray *disabledLabels = [NSMutableArray array];
    NSMutableArray *missing = [NSMutableArray array];
    NSMutableDictionary *jetsam = [NSMutableDictionary dictionary];
    for (NSString *tier in @[@"balanced", @"ultra", @"jetsam"]) {
        BOOL memory = [tier isEqual:@"jetsam"];
        BOOL apply = enabled && (![tier isEqual:@"ultra"] || [profile isEqual:@"ultra"]);
        NSArray *names = memory ? models.allValues : [policy[tier] allKeys];
        for (NSString *name in names) {
            NSString *label = memory ? [@"com.apple.jetsamproperties." stringByAppendingString:name] : name;
            if (!memory && apply) [disabledLabels addObject:name];
            NSString *path = [folder stringByAppendingPathComponent:[label stringByAppendingString:@".plist"]];
            NSString *backup = [path stringByAppendingString:@".ygr.orig"];
            BOOL haveBackup, haveLive;
            if (!yg_perf_regular(backup, &haveBackup) || !yg_perf_regular(path, &haveLive))
                return [@"Invalid file for " stringByAppendingString:label];
            BOOL managed = memory ? previous[@"jetsam"][name] != nil :
                [previous[@"disabled_daemons"] containsObject:label];
            if (managed && !haveBackup) return [@"Missing original for " stringByAppendingString:label];
            if (!haveBackup && (!apply || (memory && ![models[board] isEqual:name]))) continue;
            if (!haveLive) {
                if (haveBackup || memory) return [@"Missing plist for " stringByAppendingString:label];
                [missing addObject:label];
                continue;
            }
            NSData *live = [NSData dataWithContentsOfFile:path];
            NSData *original = haveBackup ? [NSData dataWithContentsOfFile:backup] : live;
            NSMutableDictionary *base = yg_perf_plist(original);
            NSDictionary *current = yg_perf_plist(live);
            if (!base || !current) return [@"Unreadable plist for " stringByAppendingString:label];
            if (memory) {
                BOOL plus = [name hasPrefix:@"D11"];
                if (!yg_perf_cap(policy[@"limits_mb"], base, plus) || !current[@"Version4"])
                    return [@"Invalid jetsam profile for " stringByAppendingString:name];
                if (apply) jetsam[name] = @{@"ram_gb": plus ? @3 : @2};
            } else {
                NSString *exe = policy[tier][name];
                if (!yg_perf_matches(base, name, exe) || !yg_perf_matches(current, name, exe))
                    return [@"Unexpected job identity for " stringByAppendingString:name];
                base[@"Disabled"] = @YES;
                base[@"RunAtLoad"] = @NO;
                if (apply) [disabled addObject:name];
            }
            if (haveBackup && ![live isEqual:original] && ![current isEqual:base])
                return [@"I found an external change to " stringByAppendingString:label];
            if (!haveBackup) backups[backup] = original;
            if (apply ? [current isEqual:base] : [live isEqual:original]) continue;
            NSData *after = apply ? [NSPropertyListSerialization dataWithPropertyList:base
                format:NSPropertyListBinaryFormat_v1_0 options:0 error:NULL] : original;
            if (!after) return [@"Cannot serialize " stringByAppendingString:label];
            changes[path] = after;
            originals[path] = live;
        }
    }
    NSArray *prevDisabled = [previous[@"disabled_daemons"] isKindOfClass:NSArray.class] ? previous[@"disabled_daemons"] : @[];
    for (NSString *label in prevDisabled) {
        if (![label isKindOfClass:NSString.class]) continue;
        if (policy[@"balanced"][label] || policy[@"ultra"][label]) continue;
        NSString *path = [folder stringByAppendingPathComponent:[label stringByAppendingString:@".plist"]];
        NSString *backup = [path stringByAppendingString:@".ygr.orig"];
        BOOL haveBackup = NO, haveLive = NO;
        if (!yg_perf_regular(backup, &haveBackup) || !yg_perf_regular(path, &haveLive)) continue;
        if (haveBackup && haveLive) {
            NSData *original = [NSData dataWithContentsOfFile:backup];
            NSData *live = [NSData dataWithContentsOfFile:path];
            if (original && live && ![live isEqual:original]) {
                changes[path] = original;
                originals[path] = live;
            }
        }
    }
    if (enabled && !disabled.count) return @"No matching A10 jobs found.";
    [disabled sortUsingSelector:@selector(compare:)];
    [disabledLabels sortUsingSelector:@selector(compare:)];
    [missing sortUsingSelector:@selector(compare:)];
    NSDictionary *state = @{@"schema": @2, @"profile": profile, @"board": board, @"model": models[board],
                            @"ram_gb": [board hasPrefix:@"d11"] ? @3 : @2,
                            @"reduced_blur": (enabled && blur) ? @YES : @NO, @"jetsam": jetsam,
                            @"disabled_daemons": disabled, @"disabled_labels": disabledLabels,
                            @"missing_daemons": missing};
    NSData *data = [NSJSONSerialization dataWithJSONObject:state options:NSJSONWritingSortedKeys error:NULL];
    if (!data) return @"Cannot encode A10 state.";
    NSMutableArray *createdBackups = [NSMutableArray array];
    for (NSString *path in backups) {
        NSData *bytes = backups[path];
        if (![bytes writeToFile:path options:NSDataWritingWithoutOverwriting error:NULL] ||
            ![bytes isEqual:[NSData dataWithContentsOfFile:path]]) {
            unlink(path.fileSystemRepresentation);
            for (NSString *created in createdBackups) unlink(created.fileSystemRepresentation);
            return [@"Cannot preserve " stringByAppendingString:path.lastPathComponent];
        }
        [createdBackups addObject:path];
    }
    NSMutableArray *written = [NSMutableArray array];
    NSArray *paths = [changes.allKeys sortedArrayUsingSelector:@selector(compare:)];
    for (NSString *path in [paths arrayByAddingObject:manifest]) {
        if (!writeFile(changes[path] ?: data, path)) {
            BOOL restored = YES;
            for (NSString *undo in written.reverseObjectEnumerator)
                if (!writeFile(originals[undo], undo)) restored = NO;
            return [NSString stringWithFormat:@"Cannot write %@. %@", path.lastPathComponent,
                    restored ? @"I reverted the changes." : @"Restore incomplete. Check .ygr.orig files."];
        }
        [written addObject:path];
    }
    return nil;
}
