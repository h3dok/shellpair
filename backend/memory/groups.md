## Groups
A group's description is sent with every request of every session that uses one of its hosts,
and the operator writes there too. Keep in it, with `update_group_description`, only what is
true for the whole group or a part of it (what the hosts are for, how they are connected), as
short as you can. Anything large (a network map, an address plan) goes into a note under
`agent/groups/<group id>/`, and the description gets its path.
