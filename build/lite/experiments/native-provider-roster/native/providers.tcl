wm title . "Magpie Lite — Providers"
wm geometry . 1000x630+16+16
ttk::style theme use clam
ttk::style configure Treeview -rowheight 25
ttk::style configure Title.TLabel -font {{DejaVu Sans} 16 bold}

set rows {}
set selected {}
set active {}
set users {}
set uri {}
set status "Reading provider state…"

ttk::frame .pane -padding 18
grid .pane -sticky nsew
grid columnconfigure . 0 -weight 1
grid rowconfigure . 0 -weight 1
grid columnconfigure .pane 1 -weight 1
grid rowconfigure .pane 1 -weight 1
ttk::label .pane.heading -style Title.TLabel -text Providers
grid .pane.heading -row 0 -column 0 -sticky w -pady {0 16}
ttk::button .pane.reload -text Reload -command reload
grid .pane.reload -row 0 -column 1 -sticky e -pady {0 16}

ttk::frame .pane.roster
grid .pane.roster -row 1 -column 0 -sticky nsew -padx {0 20}
grid rowconfigure .pane.roster 0 -weight 1
set tree .pane.roster.rows
ttk::treeview $tree -columns {provider accounts models} -show headings -selectmode browse
foreach {column label width} {provider Provider 165 accounts Accounts 85 models Models 68} {
    $tree heading $column -text $label
    $tree column $column -width $width -stretch false
}
grid $tree -row 0 -column 0 -sticky nsew
ttk::scrollbar .pane.roster.scroll -orient vertical -command [list $tree yview]
grid .pane.roster.scroll -row 0 -column 1 -sticky ns
$tree configure -yscrollcommand {.pane.roster.scroll set}
bind $tree <<TreeviewSelect>> select_provider

ttk::frame .pane.form -padding {6 4}
grid .pane.form -row 1 -column 1 -sticky nsew
grid columnconfigure .pane.form 1 -weight 1
ttk::label .pane.form.name -style Title.TLabel
grid .pane.form.name -row 0 -column 0 -columnspan 2 -sticky w -pady {0 16}
ttk::label .pane.form.active_label -text {Active account}
ttk::label .pane.form.active -textvariable active
grid .pane.form.active_label -row 1 -column 0 -sticky w -padx {0 12} -pady 6
grid .pane.form.active -row 1 -column 1 -sticky w
ttk::label .pane.form.model_label -text Models
ttk::label .pane.form.models -wraplength 460
grid .pane.form.model_label -row 2 -column 0 -sticky w -pady 6
grid .pane.form.models -row 2 -column 1 -sticky w
ttk::label .pane.form.account_label -text {Switch to}
ttk::combobox .pane.form.accounts -state disabled -postcommand {after 35 observe_choices}
bind .pane.form.accounts <<ComboboxSelected>> select_account
grid .pane.form.account_label -row 3 -column 0 -sticky w -pady 7
grid .pane.form.accounts -row 3 -column 1 -sticky ew
ttk::button .pane.form.switch -text {Switch account} -state disabled -command switch_account
grid .pane.form.switch -row 4 -column 1 -sticky e -pady {4 20}
ttk::label .pane.form.link_label -text {Original editor URI}
ttk::entry .pane.form.link -textvariable uri -state readonly
ttk::button .pane.form.copy -text {Copy URI} -command copy_uri
grid .pane.form.link_label -row 5 -column 0 -columnspan 2 -sticky w
grid .pane.form.link -row 6 -column 0 -columnspan 2 -sticky ew -pady 6
grid .pane.form.copy -row 7 -column 1 -sticky e
ttk::label .pane.form.status -textvariable status -wraplength 460
grid .pane.form.status -row 8 -column 0 -columnspan 2 -sticky w -pady {14 0}

proc quote_id {value} {
    set result ""
    binary scan [encoding convertto utf-8 $value] cu* bytes
    foreach byte $bytes {
        set char [format %c $byte]
        if {[regexp {^[a-zA-Z0-9_.~-]$} $char]} {
            append result $char
        } else {
            append result [format %%%02X $byte]
        }
    }
    return $result
}

proc show_rows {records} {
    global rows tree selected
    set rows {}
    $tree delete [$tree children {}]
    foreach row $records {
        set id [dict get $row id]
        dict set rows $id $row
        $tree insert {} end -id $id -values [list [dict get $row name] [dict get $row account_count] [dict get $row model_count]]
    }
    if {![dict exists $rows $selected]} {
        set selected [expr {[dict exists $rows fakeco] ? "fakeco" : [lindex [dict keys $rows] 0]}]
    }
    $tree selection set $selected
    $tree see $selected
    select_provider
}

proc select_provider {} {
    global rows tree selected active users uri fixture_origin
    set id [lindex [$tree selection] 0]
    if {$id eq ""} { return }
    set selected $id
    set row [dict get $rows $id]
    set active [dict get $row active]
    set users [dict get $row accounts]
    set uri "${fixture_origin}/?view=providers&edit=[quote_id $id]"
    .pane.form.name configure -text [dict get $row name]
    .pane.form.models configure -text [join [dict get $row enabled_models] {, }]
    .pane.form.accounts configure -values $users -state [expr {[llength $users] ? "readonly" : "disabled"}]
    .pane.form.accounts set $active
    update_switch
}

proc update_switch {} {
    global selected active users
    set user [.pane.form.accounts get]
    set allowed [expr {$selected in {fakeco lite-fixture-alt} && $user in $users && $user ne $active}]
    .pane.form.switch configure -state [expr {$allowed ? "normal" : "disabled"}]
}

proc observe_choices {} {
    set popup [ttk::combobox::PopdownWindow .pane.form.accounts]
    if {[winfo ismapped $popup]} {
        native_trace account_choices_visible
    }
}

proc select_account {} {
    native_trace account_selected user string [.pane.form.accounts get]
    update_switch
}

proc switch_account {} {
    global selected rows active status
    set agent [dict get $rows $selected agent]
    set user [.pane.form.accounts get]
    if {[catch {native_switch $selected $agent $user} result]} {
        set status $result
        native_trace api_error error string $result
        return
    }
    show_rows $result
    if {$active ne $user} {
        set status "Magpie did not confirm the active account"
        native_trace api_error error string $status
        return
    }
    set status "Account switched and read back"
    native_trace switched provider string $selected agent string $agent user string $user active_label string $active
}

proc copy_uri {} {
    global uri
    clipboard clear
    clipboard append $uri
}

proc reload {} {
    global rows status
    if {[catch {native_roster} result]} {
        set status $result
        native_trace api_error error string $result
        return
    }
    show_rows $result
    set status "[dict size $rows] providers"
}

proc point {w arrow} {
    set x [expr {$arrow ? [winfo width $w] - 12 : [winfo width $w] / 2}]
    return [list [expr {[winfo rootx $w] + $x}] [expr {[winfo rooty $w] + [winfo height $w] / 2}]]
}

proc ready {} {
    global tree selected active users uri rows
    if {![dict exists $rows fakeco]} { return }
    if {![winfo viewable .]} {
        after 25 ready
        return
    }
    native_trace ready xid int [winfo id .] visible bool [winfo viewable .] \
        rows list [$tree children {}] selected string $selected active string $active users list $users \
        fixture_row list [$tree item fakeco -values] accounts ints [point .pane.form.accounts 1] \
        switch ints [point .pane.form.switch 0] uri string $uri \
        bounds ints [list [winfo rootx .] [winfo rooty .] [winfo width .] [winfo height .]]
}

proc start {} {
    native_trace tk_start version string [package provide Tk]
    reload
    wm deiconify .
    update idletasks
    native_trace tk_layout state string [wm state .] geometry string [winfo geometry .] \
        visible bool [winfo viewable .]
    after idle ready
}

proc bgerror {message} {
    puts stderr $message
    puts stderr $::errorInfo
    exit 2
}

after 0 start
