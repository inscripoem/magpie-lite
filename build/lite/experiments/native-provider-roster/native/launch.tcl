if {$argc != 2 || [lindex $argv 0] ne "--trace"} {
    puts stderr "usage: wish-probe --trace PATH"
    exit 2
}
set ::fixture_trace [lindex $argv 1]
set root [file dirname [file normalize [info script]]]
package require Tk
load [file join $root libproviders.so] Providers
source [file join $root providers.tcl]
tkwait window .
