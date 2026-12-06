DefineFunction2 Server16_SafeLoadingInit() regs=6 flags=0x129 {
  EA_PushValueOfVar 'game'
  push 'screens'
  GetMember
  push 'playNow'
  GetMember
  push 'KickOffHub'
  GetMember
  StoreRegister r3
  Pop
  EA_PushRegister r3
  EA_PushUndefined
  Equals2
  Not
  StoreRegister r5
  Pop
  EA_PushRegister r5
  Not
  If c4_keep
  EA_PushRegister r3
  push 'prototype'
  GetMember
  push 'server16SafeSelect'
  GetMember
  EA_PushUndefined
  Equals2
  Jump c3_end
  c4_keep:
  EA_PushRegister r5
  c3_end:
  Not
  If c1_else
  EA_PushRegister r3
  push 'prototype'
  GetMember
  StoreRegister r4
  Pop
  EA_PushRegister r4
  push 'server16SafeSelect'
  EA_PushRegister r4
  push 'SelectItem'
  GetMember
  SetMember
  EA_PushRegister r4
  push 'server16SafeUpdate'
  EA_PushRegister r4
  push 'UpdateItem'
  GetMember
  SetMember
  EA_PushRegister r4
  push 'server16SafeVariant'
  push 'default'
  SetMember
  EA_PushRegister r4
  push 'server16SafeIsPlay'
  DefineFunction2 (r3:id) regs=8 flags=0x129 {
    EA_PushRegister r3
    EA_PushUndefined
    Equals2
    Not
    If c5_else
    push false
    Return
    c5_else:
    EA_PushValueOfVar 'game'
    push 'screens'
    GetMember
    push 'playNow'
    GetMember
    push 'KickOffHub'
    GetMember
    StoreRegister r4
    Pop
    EA_PushRegister r3
    EA_PushRegister r4
    push 'BTN_PLAY_MATCH'
    GetMember
    Equals2
    StoreRegister r7
    Pop
    EA_PushRegister r7
    If c10_keep
    EA_PushRegister r3
    EA_PushRegister r4
    push 'BTN_CAREER_PLAY_MATCH'
    GetMember
    Equals2
    Jump c9_end
    c10_keep:
    EA_PushRegister r7
    c9_end:
    StoreRegister r6
    Pop
    EA_PushRegister r6
    If c11_keep
    EA_PushRegister r3
    EA_PushRegister r4
    push 'BTN_CAREER_PAP_PLAY_LOCKED'
    GetMember
    Equals2
    Jump c8_end
    c11_keep:
    EA_PushRegister r6
    c8_end:
    StoreRegister r5
    Pop
    EA_PushRegister r5
    If c12_keep
    EA_PushRegister r3
    EA_PushRegister r4
    push 'BTN_CAREER_PAP_PLAY_UNLOCKED'
    GetMember
    Equals2
    Jump c7_end
    c12_keep:
    EA_PushRegister r5
    c7_end:
    Return
  }
  SetMember
  EA_PushRegister r4
  push 'UpdateItem'
  DefineFunction2 (r3:mcCell, r4:row, r5:column, r6:index) regs=10 flags=0x129 {
    EA_PushRegister r6
    EA_PushRegister r5
    EA_PushRegister r4
    EA_PushRegister r3
    push 4
    EA_PushRegister r1
    push 'server16SafeUpdate'
    CallMethod
    Pop
    EA_PushRegister r6
    push 1
    EA_PushRegister r1
    push 'mKickOffInfo'
    GetMember
    push 'GetGridButtonsAt'
    CallMethod
    StoreRegister r7
    Pop
    push 0
    EA_PushRegister r7
    push 'GetButtonId'
    CallMethod
    push 1
    EA_PushRegister r1
    push 'server16SafeIsPlay'
    CallMethod
    Not
    Not
    If c13_else
    EA_PushUndefined
    Return
    c13_else:
    EA_PushRegister r1
    push 'mcServer16Safe'
    GetMember
    StoreRegister r8
    Pop
    EA_PushRegister r8
    EA_PushUndefined
    Equals2
    StoreRegister r9
    Pop
    EA_PushRegister r9
    Not
    If c15_else
    push 0
    EA_PushRegister r1
    push 'server16SafeStart'
    CallMethod
    StoreRegister r8
    Pop
    c15_else:
    EA_PushRegister r8
    push 'cells'
    GetMember
    EA_PushRegister r6
    EA_PushRegister r3
    SetMember
    EA_PushRegister r8
    push 'titles'
    GetMember
    EA_PushRegister r6
    push 0
    EA_PushRegister r7
    push 'GetTitle'
    CallMethod
    SetMember
    push true
    push 1
    EA_PushRegister r1
    push 'server16SafeShow'
    CallMethod
    Pop
  }
  SetMember
  EA_PushRegister r4
  push 'SelectItem'
  DefineFunction2 (r3:mcCell, r4:row, r5:column, r6:index) regs=10 flags=0x129 {
    EA_PushRegister r1
    push 'mcServer16Safe'
    GetMember
    StoreRegister r7
    Pop
    EA_PushRegister r7
    EA_PushUndefined
    Equals2
    Not
    StoreRegister r9
    Pop
    EA_PushRegister r9
    Not
    If c21_keep
    EA_PushRegister r7
    push 'locked'
    GetMember
    push true
    Equals2
    Jump c20_end
    c21_keep:
    EA_PushRegister r9
    c20_end:
    StoreRegister r8
    Pop
    EA_PushRegister r8
    Not
    If c22_keep
    push 0
    EA_PushRegister r6
    push 1
    EA_PushRegister r1
    push 'mKickOffInfo'
    GetMember
    push 'GetGridButtonsAt'
    CallMethod
    push 'GetButtonId'
    CallMethod
    push 1
    EA_PushRegister r1
    push 'server16SafeIsPlay'
    CallMethod
    Jump c19_end
    c22_keep:
    EA_PushRegister r8
    c19_end:
    Not
    If c17_else
    EA_PushRegister r2
    push 'GameServices'
    GetMember
    push 'eSoundEvent'
    GetMember
    push 'CANCEL'
    GetMember
    push 1
    EA_PushRegister r2
    push 'playSound'
    CallMethod
    Pop
    EA_PushRegister r7
    push 'blocked'
    EA_PushRegister r7
    push 'blocked'
    GetMember
    push 1
    Add2
    SetMember
    EA_PushUndefined
    Return
    c17_else:
    EA_PushRegister r6
    EA_PushRegister r5
    EA_PushRegister r4
    EA_PushRegister r3
    push 4
    EA_PushRegister r1
    push 'server16SafeSelect'
    CallMethod
    Return
  }
  SetMember
  EA_PushRegister r4
  push 'server16SafeStart'
  DefineFunction2 () regs=4 flags=0x129 {
    EA_PushRegister r2
    push 'Server16SafeLoad'
    EA_PushUndefined
    SetMember
    EA_PushRegister r2
    push 'Server16SafeLoadArrived'
    push 0
    SetMember
    push 9100
    push 'mcServer16Safe'
    push 2
    EA_PushRegister r1
    push 'createEmptyMovieClip'
    CallMethod
    StoreRegister r3
    Pop
    EA_PushRegister r3
    push 'cells'
    push 0
    InitArray
    SetMember
    EA_PushRegister r3
    push 'titles'
    push 0
    InitArray
    SetMember
    EA_PushRegister r3
    push 'frames'
    push 0
    SetMember
    EA_PushRegister r3
    push 'polls'
    push 0
    SetMember
    EA_PushRegister r3
    push 'issued'
    push 0
    SetMember
    EA_PushRegister r3
    push 'seen'
    push 0
    SetMember
    EA_PushRegister r3
    push 'wait'
    push 0
    SetMember
    EA_PushRegister r3
    push 'stale'
    push 0
    SetMember
    EA_PushRegister r3
    push 'lockedPolls'
    push 0
    SetMember
    EA_PushRegister r3
    push 'pending'
    push true
    SetMember
    EA_PushRegister r3
    push 'locked'
    push true
    SetMember
    EA_PushRegister r3
    push 'text'
    EA_PushUndefined
    SetMember
    EA_PushRegister r3
    push 'blocked'
    push 0
    SetMember
    EA_PushRegister r3
    push 'diagLeft'
    push 20
    SetMember
    EA_PushRegister r3
    push 'file'
    push 0
    SetMember
    EA_PushRegister r3
    push 'top'
    EA_PushUndefined
    SetMember
    EA_PushRegister r3
    push 'state'
    EA_PushUndefined
    SetMember
    EA_PushRegister r3
    push 'label'
    EA_PushUndefined
    SetMember
    EA_PushRegister r3
    push 'newer'
    push 0
    SetMember
    EA_PushRegister r3
    push 'same'
    push 0
    SetMember
    EA_PushRegister r3
    push 'older'
    push 0
    SetMember
    EA_PushRegister r3
    push '_x'
    push -4000
    SetMember
    EA_PushRegister r3
    push '_y'
    push -4000
    SetMember
    EA_PushRegister r3
    push 'frames'
    push 15
    push 1
    Subtract
    SetMember
    EA_PushRegister r3
    push 'onEnterFrame'
    EA_PushRegister r1
    push 'server16SafeEnter'
    GetMember
    SetMember
    EA_PushRegister r3
    Return
  }
  SetMember
  EA_PushRegister r4
  push 'server16SafeEnter'
  DefineFunction2 () regs=3 flags=0x129 {
    push 0
    EA_PushRegister r1
    push '_parent'
    GetMember
    push 'server16SafeTick'
    CallMethod
    Pop
  }
  SetMember
  EA_PushRegister r4
  push 'server16SafeLoad'
  DefineFunction2 () regs=6 flags=0x129 {
    EA_PushRegister r1
    push 'mcServer16Safe'
    GetMember
    StoreRegister r3
    Pop
    EA_PushRegister r3
    push 'issued'
    EA_PushRegister r3
    push 'issued'
    GetMember
    push 1
    Add2
    SetMember
    EA_PushRegister r3
    push 'wait'
    push 0
    SetMember
    EA_PushRegister r3
    push 'file'
    EA_PushRegister r3
    push 'file'
    GetMember
    push 1
    Add2
    SetMember
    EA_PushRegister r3
    push 'file'
    GetMember
    push 4
    Greater
    Not
    If c23_else
    EA_PushRegister r3
    push 'file'
    push 1
    SetMember
    c23_else:
    EA_PushRegister r1
    push 'server16SafeVariant'
    GetMember
    StoreRegister r4
    Pop
    EA_PushRegister r4
    push 'noload'
    Equals2
    Not
    If c25_else
    EA_PushUndefined
    Return
    c25_else:
    EA_PushUndefined
    StoreRegister r5
    Pop
    EA_PushRegister r4
    push 'outside'
    Equals2
    Not
    If c27_else
    push 9101
    push 'mcServer16SafeLr'
    push 2
    EA_PushValueOfVar '_level1'
    push 'createEmptyMovieClip'
    CallMethod
    StoreRegister r5
    Pop
    Jump c28_fi
    c27_else:
    push 2
    push 'lr'
    push 2
    EA_PushRegister r3
    push 'createEmptyMovieClip'
    CallMethod
    StoreRegister r5
    Pop
    c28_fi:
    push 'server16_safeloading/state'
    EA_PushRegister r3
    push 'file'
    GetMember
    Add2
    push '.swf'
    Add2
    push 1
    EA_PushRegister r5
    push 'loadMovie'
    CallMethod
    Pop
  }
  SetMember
  EA_PushRegister r4
  push 'server16SafeTick'
  DefineFunction2 () regs=16 flags=0x129 {
    EA_PushRegister r1
    push 'mcServer16Safe'
    GetMember
    StoreRegister r3
    Pop
    EA_PushRegister r3
    push 'frames'
    EA_PushRegister r3
    push 'frames'
    GetMember
    push 1
    Add2
    SetMember
    EA_PushRegister r3
    push 'frames'
    GetMember
    push 15
    Less2
    Not
    If c29_else
    EA_PushUndefined
    Return
    c29_else:
    EA_PushRegister r3
    push 'frames'
    push 0
    SetMember
    EA_PushRegister r3
    push 'issued'
    GetMember
    push 0
    Equals2
    Not
    If c31_else
    push 0
    EA_PushRegister r1
    push 'server16SafeLoad'
    CallMethod
    Pop
    EA_PushUndefined
    Return
    c31_else:
    EA_PushRegister r3
    push 'polls'
    EA_PushRegister r3
    push 'polls'
    GetMember
    push 1
    Add2
    SetMember
    EA_PushRegister r2
    push 'Server16SafeLoadArrived'
    GetMember
    StoreRegister r4
    Pop
    EA_PushRegister r4
    EA_PushRegister r3
    push 'seen'
    GetMember
    Equals2
    Not
    StoreRegister r5
    Pop
    EA_PushRegister r3
    push 'seen'
    EA_PushRegister r4
    SetMember
    push false
    StoreRegister r6
    Pop
    EA_PushRegister r5
    Not
    If c33_else
    EA_PushRegister r2
    push 'Server16SafeLoad'
    GetMember
    StoreRegister r7
    Pop
    EA_PushRegister r7
    EA_PushUndefined
    Equals2
    Not
    If c36_else
    EA_PushUndefined
    Jump c35_end
    c36_else:
    push '|'
    push 1
    EA_PushRegister r7
    push 'split'
    CallMethod
    c35_end:
    StoreRegister r8
    Pop
    EA_PushRegister r8
    EA_PushUndefined
    Equals2
    Not
    StoreRegister r15
    Pop
    EA_PushRegister r15
    Not
    If c41_keep
    EA_PushRegister r8
    push 'length'
    GetMember
    push 3
    Less2
    Not
    Jump c40_end
    c41_keep:
    EA_PushRegister r15
    c40_end:
    StoreRegister r14
    Pop
    EA_PushRegister r14
    Not
    If c42_keep
    EA_PushRegister r8
    push 0
    GetMember
    push 'SAFELOAD'
    Equals2
    Jump c39_end
    c42_keep:
    EA_PushRegister r14
    c39_end:
    Not
    If c37_else
    EA_PushRegister r8
    push 1
    GetMember
    push 0
    Subtract
    StoreRegister r9
    Pop
    EA_PushRegister r3
    push 'top'
    GetMember
    EA_PushUndefined
    Equals2
    Not
    If c44_else
    push 1
    Jump c43_end
    c44_else:
    EA_PushRegister r9
    EA_PushRegister r3
    push 'top'
    GetMember
    Subtract
    c43_end:
    StoreRegister r10
    Pop
    EA_PushRegister r10
    push 0
    Less2
    Not
    If c45_else
    EA_PushRegister r10
    push 16777216
    Add2
    StoreRegister r10
    Pop
    c45_else:
    EA_PushRegister r10
    push 0
    Greater
    StoreRegister r14
    Pop
    EA_PushRegister r14
    Not
    If c50_keep
    EA_PushRegister r10
    push 8388608
    Less2
    Jump c49_end
    c50_keep:
    EA_PushRegister r14
    c49_end:
    Not
    If c47_else
    push true
    StoreRegister r6
    Pop
    EA_PushRegister r3
    push 'top'
    EA_PushRegister r9
    SetMember
    EA_PushRegister r3
    push 'state'
    EA_PushRegister r8
    push 2
    GetMember
    SetMember
    EA_PushRegister r3
    push 'label'
    EA_PushRegister r8
    push 3
    GetMember
    SetMember
    EA_PushRegister r3
    push 'newer'
    EA_PushRegister r3
    push 'newer'
    GetMember
    push 1
    Add2
    SetMember
    Jump c48_fi
    c47_else:
    EA_PushRegister r10
    push 0
    Equals2
    Not
    If c51_else
    EA_PushRegister r3
    push 'same'
    EA_PushRegister r3
    push 'same'
    GetMember
    push 1
    Add2
    SetMember
    Jump c52_fi
    c51_else:
    EA_PushRegister r3
    push 'older'
    EA_PushRegister r3
    push 'older'
    GetMember
    push 1
    Add2
    SetMember
    c52_fi:
    c48_fi:
    c37_else:
    c33_else:
    EA_PushRegister r6
    Not
    If c53_else
    EA_PushRegister r3
    push 'stale'
    push 0
    SetMember
    Jump c54_fi
    c53_else:
    EA_PushRegister r3
    push 'stale'
    EA_PushRegister r3
    push 'stale'
    GetMember
    push 1
    Add2
    SetMember
    c54_fi:
    EA_PushRegister r3
    push 'pending'
    GetMember
    push true
    Equals2
    StoreRegister r14
    Pop
    EA_PushRegister r14
    Not
    If c58_keep
    EA_PushRegister r3
    push 'newer'
    GetMember
    push 2
    Less2
    Not
    StoreRegister r15
    Pop
    EA_PushRegister r15
    If c60_keep
    EA_PushRegister r3
    push 'polls'
    GetMember
    push 12
    Less2
    Not
    Jump c59_end
    c60_keep:
    EA_PushRegister r15
    c59_end:
    Jump c57_end
    c58_keep:
    EA_PushRegister r14
    c57_end:
    Not
    If c55_else
    EA_PushRegister r3
    push 'pending'
    push false
    SetMember
    c55_else:
    EA_PushRegister r3
    push 'state'
    GetMember
    push 'busy'
    Equals2
    StoreRegister r14
    Pop
    EA_PushRegister r14
    Not
    If c62_keep
    EA_PushRegister r3
    push 'stale'
    GetMember
    push 20
    Less2
    Jump c61_end
    c62_keep:
    EA_PushRegister r14
    c61_end:
    StoreRegister r11
    Pop
    EA_PushRegister r3
    push 'pending'
    GetMember
    push true
    Equals2
    StoreRegister r14
    Pop
    EA_PushRegister r14
    If c64_keep
    EA_PushRegister r11
    Jump c63_end
    c64_keep:
    EA_PushRegister r14
    c63_end:
    StoreRegister r12
    Pop
    EA_PushRegister r11
    Not
    If c66_else
    EA_PushRegister r3
    push 'label'
    GetMember
    Jump c65_end
    c66_else:
    EA_PushUndefined
    c65_end:
    StoreRegister r13
    Pop
    EA_PushRegister r12
    Not
    If c67_else
    EA_PushRegister r3
    push 'lockedPolls'
    EA_PushRegister r3
    push 'lockedPolls'
    GetMember
    push 1
    Add2
    SetMember
    EA_PushRegister r3
    push 'lockedPolls'
    GetMember
    push 240
    Greater
    Not
    If c69_else
    push false
    StoreRegister r12
    Pop
    EA_PushUndefined
    StoreRegister r13
    Pop
    c69_else:
    Jump c68_fi
    c67_else:
    EA_PushRegister r3
    push 'lockedPolls'
    push 0
    SetMember
    c68_fi:
    EA_PushRegister r12
    EA_PushRegister r3
    push 'locked'
    GetMember
    Equals2
    Not
    StoreRegister r14
    Pop
    EA_PushRegister r14
    If c74_keep
    EA_PushRegister r13
    EA_PushRegister r3
    push 'text'
    GetMember
    Equals2
    Not
    Jump c73_end
    c74_keep:
    EA_PushRegister r14
    c73_end:
    Not
    If c71_else
    EA_PushRegister r3
    push 'locked'
    EA_PushRegister r12
    SetMember
    EA_PushRegister r3
    push 'text'
    EA_PushRegister r13
    SetMember
    push false
    push 1
    EA_PushRegister r1
    push 'server16SafeShow'
    CallMethod
    Pop
    c71_else:
    EA_PushRegister r3
    push 'diagLeft'
    EA_PushRegister r3
    push 'diagLeft'
    GetMember
    push 1
    Subtract
    SetMember
    EA_PushRegister r3
    push 'diagLeft'
    GetMember
    push 0
    Greater
    Not
    Not
    If c75_else
    EA_PushRegister r3
    push 'diagLeft'
    push 20
    SetMember
    c75_else:
    EA_PushRegister r5
    Not
    If c77_else
    push 0
    EA_PushRegister r1
    push 'server16SafeLoad'
    CallMethod
    Pop
    Jump c78_fi
    c77_else:
    EA_PushRegister r3
    push 'wait'
    EA_PushRegister r3
    push 'wait'
    GetMember
    push 1
    Add2
    SetMember
    EA_PushRegister r3
    push 'wait'
    GetMember
    push 2
    Less2
    Not
    Not
    If c79_else
    push 0
    EA_PushRegister r1
    push 'server16SafeLoad'
    CallMethod
    Pop
    c79_else:
    c78_fi:
  }
  SetMember
  EA_PushRegister r4
  push 'server16SafeShow'
  DefineFunction2 (r3:rebuilt) regs=12 flags=0x129 {
    EA_PushRegister r1
    push 'mcServer16Safe'
    GetMember
    StoreRegister r4
    Pop
    EA_PushRegister r4
    push 'cells'
    GetMember
    StoreRegister r5
    Pop
    EA_PushRegister r4
    EA_PushUndefined
    Equals2
    StoreRegister r10
    Pop
    EA_PushRegister r10
    If c84_keep
    EA_PushRegister r5
    EA_PushUndefined
    Equals2
    Jump c83_end
    c84_keep:
    EA_PushRegister r10
    c83_end:
    Not
    If c81_else
    EA_PushUndefined
    Return
    c81_else:
    EA_PushRegister r5
    push 'length'
    GetMember
    StoreRegister r6
    Pop
    push false
    StoreRegister r7
    Pop
    push 0
    StoreRegister r8
    Pop
    c85_for:
    EA_PushRegister r8
    EA_PushRegister r6
    Less2
    Not
    If c87_fend
    EA_PushRegister r5
    EA_PushRegister r8
    GetMember
    StoreRegister r9
    Pop
    EA_PushRegister r9
    EA_PushUndefined
    Equals2
    Not
    Not
    If c88_else
    EA_PushRegister r4
    push 'locked'
    GetMember
    push true
    Equals2
    Not
    If c90_else
    EA_PushRegister r9
    push '_alpha'
    EA_PushValueOfVar 'game'
    push 'globalClasses'
    GetMember
    push 'StyleManager'
    GetMember
    push 'ALPHA_DISABLED'
    GetMember
    SetMember
    EA_PushRegister r7
    Not
    StoreRegister r11
    Pop
    EA_PushRegister r11
    Not
    If c96_keep
    EA_PushRegister r4
    push 'text'
    GetMember
    EA_PushUndefined
    Equals2
    Not
    Jump c95_end
    c96_keep:
    EA_PushRegister r11
    c95_end:
    StoreRegister r10
    Pop
    EA_PushRegister r10
    Not
    If c97_keep
    EA_PushRegister r4
    push 'text'
    GetMember
    push ''
    Equals2
    Not
    Jump c94_end
    c97_keep:
    EA_PushRegister r10
    c94_end:
    Not
    If c92_else
    EA_PushRegister r4
    push 'text'
    GetMember
    push 1
    EA_PushRegister r9
    push 'txtScroller'
    GetMember
    push 'SetText'
    CallMethod
    Pop
    c92_else:
    push true
    StoreRegister r7
    Pop
    Jump c91_fi
    c90_else:
    EA_PushRegister r3
    Not
    Not
    If c98_else
    EA_PushRegister r9
    push '_alpha'
    push 100
    SetMember
    EA_PushRegister r4
    push 'titles'
    GetMember
    EA_PushRegister r8
    GetMember
    push 1
    EA_PushRegister r9
    push 'txtScroller'
    GetMember
    push 'SetText'
    CallMethod
    Pop
    c98_else:
    c91_fi:
    c88_else:
    c86_next:
    EA_PushRegister r8
    push 1
    Add2
    StoreRegister r8
    Pop
    Jump c85_for
    c87_fend:
  }
  SetMember
  c1_else:
}
push 0
push 'Server16_SafeLoadingInit'
CallFunction
Pop