// rich_hook.h - pure decision of rich_render.cpp's first hooked Present about FIFA's own Present table. Tested by
// bridge_core_test.cpp.
//
// FIFA's table is never chained. When it is the probe's table, the probe patch already covers it. When it differs,
// our hook can only be running because whatever sits in FIFA's slot (the F12 overlay, EWCM's DX11 UI, ...) forwarded
// the call to us, so we are already in the chain; taking that slot holder as our next would make it and us call
// each other until the stack overflows (its next is us). FIFA-table calls then simply forward through the probe
// table's next, which is what the forwarding hook expects of us.

#pragma once

namespace rich_hook {

enum class FifaTable {
    SameTable,     // FIFA presents through the probe's table: already chained there
    NotChained,    // FIFA's table differs: reached by forwarding, its slot is never written
    RefuseNested,  // we are already inside our own hook further up this thread
};

inline const char* Name(FifaTable d) {
    switch (d) {
        case FifaTable::SameTable: return "same table";
        case FifaTable::NotChained: return "FIFA table differs from probe: not chained (reached by forwarding)";
        case FifaTable::RefuseNested: return "nested call: not chained";
    }
    return "?";
}

// depth: our hook's nesting on this thread, counting this call (1 = outermost).
inline FifaTable Decide(void** probe_vtbl, void** fifa_vtbl, int depth) {
    if (depth > 1) return FifaTable::RefuseNested;
    return fifa_vtbl == probe_vtbl ? FifaTable::SameTable : FifaTable::NotChained;
}

}  // namespace rich_hook
