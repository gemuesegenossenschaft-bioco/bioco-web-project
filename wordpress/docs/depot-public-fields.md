# Depot public fields

Public output is an allowlist: depot name, map position (coordinates and the route link derived from them) and website link with its label. This applies to HTML, embedded marker JSON, map popups, the built-in list and Divi loop bindings. The record type has no public REST route. For anyone who cannot edit the depot, both private fields read as empty at the metadata level, so Divi custom-field bindings and ACF shortcodes cannot publish them either.

`depot_description` and `depot_public_address` keep their stored values but supply no public output. The second field is now labelled "Adresse (intern)"; its name stays so that no value is lost. Setting `depot_public` to false hides the record without deleting it. Records without valid coordinates or with a password are left out of the map, the list and the loop.

The release that introduces this allowlist removes the addresses and pickup days that were stored in `depot_public_address` and shown publicly until then. Text modules in saved native cards that use the address binding render empty until an editor removes them.

A code release must not run the depot seed import or change the records. Check names, coordinates, website destinations, hidden-record behavior and the absence of private values in HTML, JSON and popups. Native Divi map/card arrangement and save/reopen remain the rest of #209.
