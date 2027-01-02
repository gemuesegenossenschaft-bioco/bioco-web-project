# Depot public fields

Public output is an allowlist: depot name, approved address with pickup day (`depot_public_address`), map position (coordinates and the route link derived from them) and website link with its label. This applies to HTML, embedded marker JSON, map popups, the built-in address list and Divi loop bindings.

`depot_description` keeps the detailed descriptions and contacts. It supplies no public output, and the record type has no public REST route. For anyone who cannot edit the depot, the field reads as empty at the metadata level, so Divi custom-field bindings and ACF shortcodes cannot publish it either. Never copy its text into the public address.

Setting `depot_public` to false hides the record without deleting it. Records without valid coordinates or with a password are left out of the map, the list and the loop.

A code release must not run the depot seed import or change the records. Check names, addresses, pickup days, coordinates, website destinations, hidden-record behavior and the absence of private notes in HTML, JSON and popups. Native Divi map/card arrangement and save/reopen remain the rest of #209.
