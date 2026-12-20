// rich_hook.h - pure decision of rich_render.cpp's first hooked Present: may FIFA's own Present table be chained,
// with the pointer its slot holds becoming our "next" for that table? Tested by bridge_core_test.cpp.
//
// Why the caller matters: when FIFA's table differs from the probe's, our hook only runs because something in
// FIFA's slot forwarded the call to us (typically the F12 overlay, whose own next is our hook). Taking that slot
// holder as our next would make the two hooks call each other forever (stack overflow inside FIFA). The caller is
// identified by module: the module containing our return address versus the module containing the slot's
// function. Anything unproven is refused; refusing only means FIFA-table calls use the probe table's next, which
// is what the forwarding hook already expects of us.

#pragma once

namespace rich_hook {

enum class FifaTable {
    SameTable,     // FIFA presents through the probe's table: already chained
    Chain,         // chain FIFA's table; the slot holder becomes our next for it
    RefuseNested,  // we are already inside our own hook further up this thread
    RefuseSelf,    // the slot already holds our hook: never our own hook as next
    RefuseCaller,  // the slot holder is (or may be) the hook that called us
};

inline const char* Name(FifaTable d) {
    switch (d) {
        case FifaTable::SameTable: return "same table";
        case FifaTable::Chain: return "chained on FIFA's table";
        case FifaTable::RefuseNested: return "refused: nested call";
        case FifaTable::RefuseSelf: return "refused: FIFA's slot already holds this hook";
        case FifaTable::RefuseCaller: return "refused: FIFA's slot holds the hook that called us";
    }
    return "?";
}

// depth: our hook's nesting on this thread, counting this call (1 = outermost). slot: what FIFA's table holds in
// the Present slot now. slot_module / caller_module: module bases of `slot` and of our return address (nullptr:
// unknown).
inline FifaTable Decide(void** probe_vtbl, void** fifa_vtbl, int depth, const void* self, const void* slot,
                        const void* slot_module, const void* caller_module) {
    if (fifa_vtbl == probe_vtbl) return FifaTable::SameTable;
    if (depth > 1) return FifaTable::RefuseNested;
    if (slot == self) return FifaTable::RefuseSelf;
    if (!slot || !slot_module || slot_module == caller_module) return FifaTable::RefuseCaller;
    return FifaTable::Chain;
}

}  // namespace rich_hook
