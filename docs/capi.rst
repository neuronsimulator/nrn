C API
=====

.. contents::
    :local:
    :depth: 2

Initialization
--------------

.. c:function:: int nrn_init(int argc, const char** argv)

    Initialize the NEURON environment. This function must be called before using any other NEURON API functions.
    The initialization sets up the NEURON interpreter and internal data structures.

    :param argc: Argument count (should be at least 1, the name of the program)
    :param argv: Argument vector (length should be one longer than argc and end with ``nullptr``).
    :returns: 0 on success, non-zero on failure.

    **Usage Pattern:**

    This function is called at the beginning of a NEURON session. 
    The arguments are passed to the NEURON simulator as if it was launched with that argv.
    The first argument is typically the program name (e.g., "NEURON").
    Some error messages may include the program name.
    If NEURON is already running (``nrniv`` or an earlier call started it), this
    does nothing and returns 0.

    **Example:**
    
    .. code-block:: c++

        static std::array<const char*, 4> argv = {"NEURON", "-nogui", "-nopython", nullptr};

        if (nrn_init(3, argv.data()) != 0) {
            // handle initialization error
        }

.. c:function:: void nrn_stdout_redirect(int (*myprint)(int, char*))

    Redirect NEURON's stdout to a custom print function. This allows capturing NEURON's output
    and redirecting it to alternative destinations (e.g., Jupyter notebook or MATLAB command window).

    :param myprint: Function pointer for custom printing. The function should accept two parameters:
                    stream (1 for stdout, other values for stderr) and the message string.


    **Example:**
    
    .. code-block:: c
    
        int my_print_func(int stream, char* msg) {
            if (stream == 1) {
                printf("[STDOUT] %s", msg);
            } else {
                printf("[STDERR] %s", msg);
            }
            return 0;
        }
        
        nrn_stdout_redirect(my_print_func);


Sections
--------

.. c:function:: Section* nrn_section_new(const char* name)

    Create a new Section with the given name. Sections are the fundamental building blocks
    of NEURON morphologies, representing cable segments of neurons. HOC functions can
    see the Section name but they cannot be referred to directly in HOC like a Section created
    in HOC (i.e., they do not occupy the HOC namespace). The returned Section pointer is used
    in subsequent operations to reference the Section.

    Deleting the Section with HOC's ``delete_section`` releases the memory this function
    allocated for it (its Symbol, name and item). It is not released for a Section created
    while a template method is running, one unnamed with ``SectionRef.unname()`` (HOC then
    refuses to delete it, and after ``SectionRef.rename()`` deletes it without releasing
    this memory), or one removed any other way.

    :param name: Name of the new Section (must be unique within the model).
    :returns: Pointer to the newly created Section object.

    **C Usage:**
    
    .. code-block:: c
    
        Section* soma = nrn_section_new("soma");
        Section* dendrite = nrn_section_new("dendrite");

    **Python Equivalent:**
    
    .. code-block:: python
    
        from neuron import n
        soma = n.Section('soma')
        dendrite = n.Section('dendrite')

.. c:function:: bool nrn_section_owner_hooks_set(nrn_section_owner_name_func name, nrn_section_owner_cell_func cell, nrn_section_owner_cell_equals_func cell_equals, char* error_msg, size_t error_msg_size)

    Install the hooks NEURON uses for sections owned by an object of the calling
    interface (see :c:func:`nrn_section_new_owned`), such as a Python or MATLAB
    ``Section``. NEURON's Python interface installs them for its sections.
    Only one set of hooks can be installed at a time. Each hook gets the
    ``Section*``; :c:func:`nrn_section_owner_get` gives its owner.

    :param name: Returns the section's name, such as ``"cell.soma"``. Called only
        for owned sections, and can be called inside :c:func:`nrn_section_new_owned`
        (before it returns) and :c:func:`nrn_section_owned_release`. It must not
        return ``NULL``, the string must stay valid until the next call, and a
        section's name must not change while it is owned (the ``_pysec`` lookup
        is keyed by it). Keep it under 190 characters: BBSaveState reads it back
        into a fixed buffer. A section without a name must be named
        ``__nrnsec_0x<address>``; such
        sections are left out of the ``_pysec`` lookup, as are names with
        ``<``. The lookup finds a name of one or two parts, ``soma`` or
        ``cell.soma``, each a HOC name with an optional ``[index]``; it does
        not find a name of more parts, such as ``layer.cell.soma``, or a name
        that more than one section has.
    :param cell: Returns the owning cell with a new reference, or ``NULL``. Called
        for any section, so it must return ``NULL`` for sections it does not own.
    :param cell_equals: Returns nonzero if the section belongs to the given cell.
        It is called for any section without a HOC cell, so it must return 0 for one
        this interface does not own.
    :param error_msg: Buffer for a diagnostic if installation fails.
    :param error_msg_size: Size of ``error_msg``.
    :returns: ``true`` on success. ``false`` if a hook is ``NULL``, if different
        hooks are already installed (see :c:func:`nrn_section_owner_hooks_clear`).

    The hooks are used by :func:`secname`, :func:`section_owner`,
    :meth:`ParallelContext.gid2cell`, :meth:`NetCon.precell`,
    :meth:`NetCon.precelllist` and :meth:`NetCon.postcelllist`,
    :meth:`CVode.netconlist`,
    :meth:`CVode.statename`, the ``_pysec`` name lookup and
    :class:`BBSaveState`. They must not raise HOC errors. :class:`BBSaveState`
    saves an owned section's cell only if it is a ``PythonObject`` known to an
    installed Python provider; for no cell or any other cell, including a
    point process or a HOC cell that also has HOC sections, the save stops
    with a HOC error. It knows each section of a Python cell by the part of
    its name after the last dot (all of a name without a dot), which must not
    be empty and must differ from the other sections' in the cell.

    If other hooks are installed when NEURON's Python interface creates its first
    Section, its Sections are created without an owner, as by
    :c:func:`nrn_section_new`: their names lack the cell prefix, and NEURON does
    not see their cell.

.. c:function:: bool nrn_section_owner_hooks_clear(char* error_msg, size_t error_msg_size)

    Remove the installed section owner hooks, whoever installed them, so that
    :c:func:`nrn_section_owner_hooks_set` can install others.

    :param error_msg: Buffer for a diagnostic if the hooks are not removed.
    :param error_msg_size: Size of ``error_msg``.
    :returns: ``true`` on success. ``false`` while any owned section exists (by
        any provider).

    Do not replace the hooks of NEURON's Python interface in a process that will
    create more Python Sections: the interface does not notice, and the new hooks
    are called with its owner values.

.. c:function:: Section* nrn_section_new_owned(void* owner)

    Create a section owned by an object of the calling interface. It has no HOC
    name of its own; its name and cell come from the hooks installed with
    :c:func:`nrn_section_owner_hooks_set`.

    :param owner: Opaque pointer to the owning object, stored with the section.
    :returns: The new section, or ``NULL`` if ``owner`` is ``NULL`` or the hooks
        installed are not the ones from :c:func:`nrn_section_owner_hooks_set`.

    Call :c:func:`nrn_section_owned_release` when the owner is destroyed.

.. c:function:: void* nrn_section_owner_get(Section* sec)

    The owner a section was created with, for the hooks: it is available
    inside :c:func:`nrn_section_new_owned` before that returns.

    :param sec: A section, or ``NULL``.
    :returns: The ``owner`` given to :c:func:`nrn_section_new_owned`, or ``NULL``
        for a section that is not owned, has been deleted, or is ``NULL``.

.. c:function:: void nrn_section_owned_release(Section* sec)

    Release a section created with :c:func:`nrn_section_new_owned` when its owner
    is destroyed. The section is freed; if HOC already deleted it
    (``delete_section``), only the reference HOC kept for the owner is dropped.
    The name hook is called once more, to remove the ``_pysec`` entry.

    :param sec: The section, or ``NULL`` (no effect).

.. c:function:: void nrn_section_connect(Section* child_sec, double child_x, Section* parent_sec, double parent_x)

    Connect a child Section to a parent Section at specified locations. This defines
    the topological structure of the neuron. Typically, dendrites and axons
    are connected to the soma, and further branches are connected to primary dendrites.
    That is, the 0 end of the child is usually connected to the 1 end of the parent.

    :param child_sec: Pointer to the child Section to be connected.
    :param child_x: Connection point on child Section (must be either 0 or 1, but typically 0).
    :param parent_sec: Pointer to the parent Section.
    :param parent_x: Connection point on parent Section (any value between 0 and 1, but typically 1).


    **C Usage:**
    
    .. code-block:: c
    
        // Connect beginning of dendrite to end of soma
        nrn_section_connect(dendrite, 0.0, soma, 1.0);

    **Python Equivalent:**
    
    .. code-block:: python
    
        # Connect beginning of dendrite to end of soma
        dendrite.connect(soma(1))

.. c:function:: void nrn_section_length_set(Section* sec, double length)

    Set the length of a Section in microns.

    :param sec: Pointer to the Section.
    :param length: Length in microns.

    **C Usage:**
    
    .. code-block:: c
    
        nrn_section_length_set(soma, 20.0);    // Set soma length to 20 μm
        nrn_section_length_set(dendrite, 100.0); // Set dendrite length to 100 μm

    **Python Equivalent:**
    
    .. code-block:: python
    
        soma.L = 20    # Set soma length to 20 μm
        dendrite.L = 100   # Set dendrite length to 100 μm

.. c:function:: double nrn_section_length_get(Section* sec)

    Get the length of a Section in microns.

    :param sec: Pointer to the Section.
    :returns: Length of the Section in microns.

    **C Usage:**
    
    .. code-block:: c
    
        double length = nrn_section_length_get(soma);

    **Python Equivalent:**
    
    .. code-block:: python
    
        length = soma.L  # Get soma length

.. c:function:: double nrn_section_Ra_get(Section* sec)

    Get the axial resistance (Ra) of a Section in ohm⋅cm.
    Ra represents the resistance of the cytoplasm along the length of the Section.
    Lower values indicate better electrical connectivity.

    :param sec: Pointer to the Section.
    :returns: Axial resistance in ohm⋅cm.

    **C Usage:**
    
    .. code-block:: c

        double Ra = nrn_section_Ra_get(soma);
    
    .. note:: 

        Ra and rallbranch are Section level properties; they are not range variables
        and do not vary within a Section.

.. c:function:: void nrn_section_Ra_set(Section* sec, double val)

    Set the axial resistance (Ra) of a Section in ohm⋅cm.

    :param sec: Pointer to the Section.
    :param val: Axial resistance value in ohm⋅cm.

    **C Usage:**
    
    .. code-block:: c
    
        nrn_section_Ra_set(soma, 100.0);  // Set axial resistance to 100 ohm⋅cm

    **Python Equivalent:**
    
    .. code-block:: python
    
        soma.Ra = 100  # Set axial resistance to 100 ohm⋅cm

.. c:function:: double nrn_section_rallbranch_get(const Section* sec)

    Get the Rallbranch value of a Section. This is used in models with branching corrections.

    :param sec: Pointer to the Section.
    :returns: Rallbranch value.

    .. note:: 

        Ra and rallbranch are Section level properties; they are not range variables
        and do not vary within a Section.

.. c:function:: void nrn_section_rallbranch_set(Section* sec, double val)

    Set the Rallbranch value of a Section.

    :param sec: Pointer to the Section.
    :param val: Rallbranch value to set.

.. c:function:: char const* nrn_secname(Section* sec)

    Get the name of a Section.

    :param sec: Pointer to the Section.
    :returns: Null-terminated string containing the Section name.

    **Usage Pattern:**

    Used for debugging, logging, or displaying Section information.
    Inside of a loop, this is sometimes used to identify the Section category
    (e.g., does the Section name start with ``dend``? If so, maybe we have a special
    rule for how to handle dendrites), but that effect could also be obtained by
    using a SectionList.

    Once a Section has been created, its name cannot be changed.

    **C Usage:**
    
    .. code-block:: c
    
        const char* name = nrn_secname(soma);

    **Python Equivalent:**
    
    .. code-block:: python
    
        name = str(soma)

.. c:function:: void nrn_section_push(Section* sec)

    Push a Section onto the Section stack, making it the currently accessed Section.
    Many NEURON operations work on the currently accessed Section.

    :param sec: Pointer to the Section to push.

    **Usage Pattern:**

    Used when you need to perform operations that require a Section to be "currently accessed."
    Always pair with ``nrn_section_pop()`` to restore the previous state.

    A call to a NEURON function from Python with a ``sec=`` effectively pushes the Section,
    runs the function, and then pops the Section.

    **C Usage:**
    
    .. code-block:: c
    
        nrn_section_push(soma);           // Make soma current
        // Perform operations on the soma
        nrn_section_pop();                // Restore previous Section

    .. seealso::
    
        :c:func:`nrn_section_pop`

.. c:function:: void nrn_section_pop(void)

    Pop the top Section from the Section stack, restoring the previously accessed Section.

    **Usage Pattern:**

    Always used after ``nrn_section_push()`` to restore the Section stack state.

    .. seealso::
    
        :c:func:`nrn_section_push`

.. c:function:: void nrn_mechanism_insert(Section* sec, const Symbol* mechanism)

    Insert a density mechanism into a Section. 

    :param sec: Pointer to the target Section.
    :param mechanism: Symbol representing the mechanism to insert.

    **Usage Pattern:**
    Used to add biophysical properties to Sections. 
    Density mechanisms are present at all locations within the Section, but their
    properties (when specified as RANGE) may vary within the Section.
    Built-in mechanisms include 'pas' (passive) and 'hh' (Hodgkin-Huxley). 
    Others are available from many sources, including `ModelDB <https://modeldb.science>`_ 
    and `Channelpedia <https://channelpedia.epfl.ch>`_.

    **C Usage:**
    
    .. code-block:: c
    
        Symbol* pas_symbol = nrn_symbol("pas");
        nrn_mechanism_insert(soma, pas_symbol);  // Insert passive mechanism
        
        Symbol* hh_symbol = nrn_symbol("hh");
        nrn_mechanism_insert(soma, hh_symbol);   // Insert Hodgkin-Huxley mechanism

    **Python Equivalent:**
    
    .. code-block:: python
    
        soma.insert('pas')  # Insert passive mechanism; or alternatively soma.insert(n.pas)
        soma.insert('hh')   # Insert Hodgkin-Huxley mechanism
        
    .. seealso::
    
        :c:func:`nrn_symbol`    

.. c:function:: nrn_Item* nrn_allsec(void)

    Get all Sections in the current model.

    :returns: Pointer to a ``nrn_Item`` containing the list of all Sections.

    **Usage Pattern:**

    Used with :c:func:`nrn_sectionlist_iterator_new` to iterate over all Sections
    in the model, often for applying operations globally or for analysis purposes.
    This is equivalent to using ``n.allsec()`` in Python and shares the same caveats.
    In particular, future versions of the model may introduce new Sections whose
    properties would be different, so consider using specifically chosen SectionLists
    instead of looping over all Sections.

    **C Usage:**
    
    .. code-block:: c
    
        nrn_Item* all_sections = nrn_allsec();
        // Use iterator to process all sections
        SectionListIterator* iter = nrn_sectionlist_iterator_new(all_sections);
        Section* sec;
        while ((sec = nrn_sectionlist_iterator_next(iter)) != NULL) {
            // Process Section
        }
        nrn_sectionlist_iterator_free(iter);

    **Python Equivalent:**
    
    .. code-block:: python
    
        for sec in n.allsec():
            # Process Section
            pass

.. c:function:: nrn_Item* nrn_sectionlist_data(const Object* obj)

    Given a NEURON ``SectionList`` object, return a ``nrn_Item*`` that can be used to
    loop over the Sections.

    :param obj: Pointer to a SectionList object.
    :returns: ``nrn_Item*`` suitable for iteration.

    The ``nrn_Item*`` returned can be used for loops in the same way as the ``all_sections`` variable in
    the example in :c:func:`nrn_allsec`.

.. c:function:: Section* nrn_section_parent(Section* sec)

    Return the Section that ``sec`` is connected to, or ``NULL`` if ``sec`` is a
    root.

    This is the direct connectivity, the same Section a HOC ``SectionRef``'s
    ``parent`` yields. It reads the connectivity directly, without creating a
    ``SectionRef`` object.

    :param sec: The Section whose parent is wanted.
    :returns: The parent Section, or ``NULL`` if ``sec`` has no parent (or is
        ``NULL``).

.. c:function:: Section* nrn_section_trueparent(Section* sec)

    Return the *true* parent of ``sec``, or ``NULL`` if there is none.

    The true parent (``SectionRef``'s ``trueparent``) is normally the parent,
    but a Section connected to the ``0`` end of its parent shares that parent's
    true parent, so the relationship climbs until a connection that is not at
    the parent's beginning.

    :param sec: The Section whose true parent is wanted.
    :returns: The true parent Section, or ``NULL`` if there is none (or ``sec``
        is ``NULL``).

.. c:function:: Section* nrn_section_child(Section* sec)

    Return the first child Section connected to ``sec``, or ``NULL`` if it has
    none.

    Walk the remaining children with :c:func:`nrn_section_sibling`. The order
    matches ``SectionRef``'s ``child[i]``.

    :param sec: The parent Section.
    :returns: The first child Section, or ``NULL`` (also if ``sec`` is ``NULL``).

.. c:function:: Section* nrn_section_sibling(Section* sec)

    Return the next Section that shares ``sec``'s parent, or ``NULL`` if ``sec``
    is the last child.

    Paired with :c:func:`nrn_section_child`, this iterates every child of a
    Section:

    .. code-block:: c

        for (Section* c = nrn_section_child(parent); c; c = nrn_section_sibling(c)) {
            printf("%s\n", nrn_secname(c));
        }

    :param sec: A Section.
    :returns: The next sibling Section, or ``NULL`` (also if ``sec`` is
        ``NULL``).

.. c:function:: int nrn_sectionlist_to_array(nrn_Item* sl, Section** buf, int maxlen)

    Snapshot a section list into a caller-provided array in one call.

    This is the batched form of :c:func:`nrn_sectionlist_iterator_new`: it fills
    ``buf`` with the live Sections of ``sl`` in a single crossing of the API
    boundary rather than one crossing per Section, which speeds up building a
    section array (for example an ``allsec`` gather, rebuilt whenever the
    topology changes). Semi-deleted Sections are skipped; the list is not
    modified.

    Up to ``maxlen`` Sections are written, but the return value is always the
    **total** number of live Sections, so a return greater than ``maxlen`` means
    the buffer was too small and the snapshot is truncated. Call once with
    ``buf = NULL`` and ``maxlen = 0`` to get that total first, then size the
    buffer to it. (Detecting whether a *cached* snapshot has since gone stale is
    a separate concern, handled by watching ``structure_change_cnt``, not by
    re-counting.)

    :param sl: A section list from :c:func:`nrn_allsec` or
        :c:func:`nrn_sectionlist_data`.
    :param buf: Array that receives up to ``maxlen`` ``Section*`` entries. May be
        ``NULL`` only if ``maxlen`` is 0 (to count without writing).
    :param maxlen: Capacity of ``buf``.
    :returns: The total number of live Sections in ``sl``, or 0 if ``sl`` is
        ``NULL``.

    **C Usage:**

    .. code-block:: c

        int n = nrn_sectionlist_to_array(nrn_allsec(), NULL, 0);  // count pass
        Section** secs = malloc(n * sizeof(Section*));
        int total = nrn_sectionlist_to_array(nrn_allsec(), secs, n);
        for (int i = 0; i < total; i++) {
            printf("%s\n", nrn_secname(secs[i]));
        }
        free(secs);

.. c:function:: bool nrn_section_is_active(const Section* sec)

    Check if a Section is active (exists and is valid).

    :param sec: Pointer to the Section to check.
    :returns: ``true`` if the Section is active, ``false`` otherwise.

    **Usage Pattern:**

    Used for validation before performing operations on Sections, especially
    when Sections might have been deleted or are from external sources.
    Inactive Sections might arise if the Section has been explicitly deleted
    but is referenced in a SectionList. Each iteration over a SectionList
    checks for inactive Sections and removes them (they are not returned).
    Only after there are no references to a deleted Section will its memory be freed.

.. c:function:: const size_t* nrn_section_change_counter(void)

    The address of a count that goes up each time a Section is deleted and each
    time an existing Section's ``nseg`` changes. Making or connecting a Section,
    3-D point edits and :c:func:`nrn_finitialize` leave it as it is. Code that
    runs during the change (a Python object freed with the Section's nodes, for
    example) already sees a new count, and an ``nseg`` change moves it again
    once the new nodes are set up. The address is the same for the life of the
    process. The count is a plain ``size_t``, not atomic: read it on the
    thread that changes the model.

    A caller that read the count, then found a Section active with
    :c:func:`nrn_section_is_active`, knows the Section is still active, with the
    same ``nseg``, while the count still reads the same. Read the count before
    the check, not after. Reading it through the pointer takes no function call,
    which matters to a caller for whom each call is costly, such as Python's
    ``ctypes``.

    Code that runs during an ``nseg`` change must not read or write the segments
    of the Section being changed, or the ``x = 0`` end of a Section connected to
    it, even though both Sections are active. Checking the count and whether the
    Sections are active does not make access safe during the change. Defer the
    access until the change returns.

    This holds with the default ``keep_nseg_parm(1)`` too: the old nodes that
    are not reused are freed during the change, and a connected Section's end
    can still be one of them. With ``keep_nseg_parm(0)`` all the old nodes are
    freed one by one while the Section keeps its old ``nseg``. This is a
    limitation of NEURON, not of the count
    (`#3989 <https://github.com/neuronsimulator/nrn/issues/3989>`_).

    A destructor is the usual way such code gets to run. Here NEURON holds the
    only reference to a Python callable:

    .. code-block:: python

        from neuron import n

        class Recorder:
            def __call__(self):
                pass

            def __del__(self):
                # Runs in the middle of ``s.nseg = 1``: do not touch segments here.
                print("freed")

        s = n.Section("s")
        s.nseg = 3
        nc = n.NetCon(s(5 / 6)._ref_v, None, sec=s)
        nc.record(Recorder())
        s.nseg = 1  # prints "freed"

    The ``nseg`` change frees the node at ``s(5 / 6)``. The NetCon was watching
    that node's voltage, so its source is deleted. That drops the last reference
    to the callable, and Python runs ``__del__`` at once, before the change is
    finished.

    A caller that keeps a ``Section*`` to check again later must hold a
    reference to it (:c:func:`nrn_section_ref`) for as long as it keeps the
    pointer. Once the count moves, the Section may be deleted, and without a
    reference its memory can be freed or reused by a new Section.

    **C Usage:**

    .. code-block:: c

        const size_t* changes = nrn_section_change_counter();
        nrn_section_ref(sec);  // held while sec is kept and checked again
        size_t seen = *changes;
        if (nrn_section_is_active(sec)) {
            int nseg = nrn_nseg_get(sec);
            // ... while *changes == seen, sec is active and has nseg segments
        }
        // ... when sec is no longer kept:
        nrn_section_unref(sec);

.. c:function:: void nrn_section_ref(Section* sec)

    Increase the Section's reference count. Sections with active references will
    not be free'd from memory.

    :param sec: Pointer to the Section to reference.

.. c:function:: void nrn_section_unref(Section* sec)

    Decrease the Section's reference count. Sections with active references will
    not be free'd from memory.

    :param sec: Pointer to the Section to unreference.

.. c:function:: Section* nrn_cas(void)

    Get the currently accessed Section (top of the Section stack).

    :returns: Pointer to the currently accessed Section, or NULL if stack is empty.

    **Usage Pattern:**

    Used to determine which Section is currently active for operations that
    depend on the Section stack state.

    **C Usage:**
    
    .. code-block:: c
    
        Section* current_sec = nrn_cas();  // Get currently accessed Section

    **Python Equivalent:**
    
    .. code-block:: python
    
        current_sec = n.cas()  # Get currently accessed Section


Segments
--------

.. c:function:: int nrn_nseg_get(const Section* sec)

    Get the number of segments in a Section. Segments are computational compartments
    within a Section used for numerical integration.

    :param sec: Pointer to the Section.
    :returns: Number of segments in the Section.

    **Usage Pattern:**

    The number of segments determines the spatial resolution of the simulation.
    More segments provide higher accuracy but increase computational cost.
    The number of segments is sometimes set based on the d-lambda rule.

    **C Usage:**
    
    .. code-block:: c
    
        int n_segments = nrn_nseg_get(soma);

    **Python Equivalent:**
    
    .. code-block:: python
    
        n_segments = soma.nseg  # Get number of segments

.. c:function:: void nrn_nseg_set(Section* sec, int nseg)

    Set the number of segments in a Section.

    :param sec: Pointer to the Section.
    :param nseg: Number of segments to set (must be ≥ 1).

    **Usage Pattern:**

    Typically set based on the d-lambda rule or manual specification for accuracy.
    Common values are 1, 3, 5, etc. (We recommend using odd numbers for nseg, so
    that there is always a node centered around the Section center. With an even number of segments,
    the center node would be at the border between two segments.)

    **C Usage:**
    
    .. code-block:: c
    
        nrn_nseg_set(soma, 1);     // Single compartment
        nrn_nseg_set(dendrite, 5); // Five compartments 

    **Python Equivalent:**
    
    .. code-block:: python
    
        soma.nseg = 1     # Single compartment
        dendrite.nseg = 5 # Five compartments

.. c:function:: void nrn_segment_diam_set(Section* sec, double x, double diam)

    Set the diameter of a segment (specified as normalized position x along the Section).
    On a section with 3-d points whose diameters are pending (just after :func:`pt3dadd`), the
    segment diameters are derived from the points first, as :c:func:`nrn_rangevar_set` does.

    :param sec: Pointer to the Section.
    :param x: Normalized position along Section (0.0 to 1.0).
    :param diam: Diameter in microns.

    **Usage Pattern:**

    Used to define the morphological shape of Sections. The diameter can vary
    along the length of a Section to model tapering dendrites or axons.

    **C Usage:**
    
    .. code-block:: c
    
        // Set at specific location
        nrn_segment_diam_set(soma, 0.5, 25.0);  // Set diameter at middle to 25 μm

        // Set diameter for all of dend uniformly
        int nseg = nrn_nseg_get(dend);
        for (int i = 0; i < nseg; i++) {
            double x = (i + 0.5) / nseg;
            nrn_segment_diam_set(dend, x, 10.0); // Set each segment diameter to 10 μm
        }

    **Python Equivalent:**
    
    .. code-block:: python
    
        # Set at specific location
        soma(0.5).diam = 25   # Set diameter at middle of Section

        # Set diameter everywhere
        dend.diam = 10
    
    .. warning::

        Setting segment diameters will have no effect if 3d points have been specified
        for that Section via ``pt3dadd``. To allow diameter specification after that,
        first call ``pt3dclear`` to remove the 3d points.

.. c:function:: double nrn_segment_diam_get(Section* sec, double x)

    Get the diameter of a segment at normalized position x along the Section.

    :param sec: Pointer to the Section.
    :param x: Normalized position along Section (0.0 to 1.0).
    :returns: Diameter in microns at the specified position.

    When the section geometry is defined by 3d points (:func:`pt3dadd`), the
    segment diameter is derived from those points. This getter triggers that
    recompute if it is pending, so the value is correct even before an explicit
    geometry pass such as :func:`define_shape` or :func:`finitialize`.
    Non-positive segment diameters are clamped to ``1e-6`` during this
    recompute without propagating a HOC error across the C API.

    **C Usage:**

    .. code-block:: c

        double diameter = nrn_segment_diam_get(soma, 0.5);  // Get diameter at middle

    **Python Equivalent:**

    .. code-block:: python

        diameter = soma(0.5).diam  # Get diameter at middle of Section

.. c:function:: int nrn_segment_node_index(Section* sec, double x)

    Get the index of the node for the segment at normalized position x along
    the Section, in NEURON's internal node array. Node indices become canonical
    once the tree has been set up (for example after :func:`finitialize`).

    :param sec: Pointer to the Section.
    :param x: Normalized position along Section (0.0 to 1.0).
    :returns: The node index, or -1 if sec is NULL or has been deleted.

    **C Usage:**

    .. code-block:: c

        int idx = nrn_segment_node_index(soma, 0.5);  // node index at middle

    **Python Equivalent:**

    .. code-block:: python

        idx = soma(0.5).node_index()  # node index at middle of Section

.. c:function:: int nrn_segment_mechanisms(Section* sec, double x, Symbol** mechanisms, int max)

    List the mechanisms in the node of the segment at normalized position x,
    in the order of the node's property list. That is the order in which
    Python's ``for mech in seg`` yields density mechanisms; it depends on the
    order the mechanisms were added to the node and can differ between nodes
    of one Section after an ``nseg`` change. The list includes every property
    of the node: built-in ones such as ``capacitance`` and ``morphology``, ions
    and point processes as well as density mechanisms.

    :param sec: Pointer to the Section.
    :param x: Normalized position along Section (0.0 to 1.0).
    :param mechanisms: Array that receives up to ``max`` mechanism symbols, or
        ``NULL`` to only count them.
    :param max: Size of ``mechanisms``.
    :returns: The number of mechanisms in the node, which may exceed ``max``;
        -1 if sec is NULL or has been deleted, or if x is outside 0 to 1 or NaN.
        At x = 0 and x = 1 the node is the end node, as for :c:func:`nrn_segment_node_index`.
        x = ``sec.orientation()`` (normally 0) of a child Section is the parent's
        node it connects to, with that node's mechanisms. The other end of a child
        Section and both ends of a root Section have no density mechanisms, with one
        exception: if the Section has ``extracellular``, those end nodes list it too.
        Otherwise they list only what was placed there, such as a point process at
        that end, and the count is 0 when there is none.

    **C Usage:**

    .. code-block:: c

        Symbol* mechs[32];
        int n = nrn_segment_mechanisms(soma, 0.5, mechs, 32);
        for (int i = 0; i < n && i < 32; ++i) {
            printf("%s\n", nrn_symbol_name(mechs[i]));
        }

    **Python Equivalent:**

    .. code-block:: python

        names = [mech.name() for mech in soma(0.5)]  # density mechanisms only

.. c:function:: void nrn_rangevar_push(Symbol* sym, Section* sec, double x)

    Push a range variable for a Section at position x onto the NEURON stack.
    Range variables are properties that can vary along the length of a Section.

    :param sym: Symbol representing the range variable.
    :param sec: Pointer to the Section.
    :param x: Normalized position along Section (0.0 to 1.0).

    **Usage Pattern:**

    Push a range variable when it is the argument to a NEURON function/method call.
    For memory safety, use functions like this instead of passing around raw pointers.

    **Example:**

    .. code-block:: c
    
        // Push the range variable for soma(0.5).v onto the stack
        // Assumes soma is a Section* and we wish to record the voltage at 0.5 over time
        Symbol* sym = nrn_symbol("v");
        nrn_rangevar_push(sym, soma, 0.5);

        // Now you can use this pushed variable in a method call
        // For example, assume vec is a NEURON Vector Object*
        nrn_method_call(vec, "record", 1);  // Call record method with 1 argument (the pushed range variable)

.. c:function:: double nrn_rangevar_get(Symbol* sym, Section* sec, double x)

    Get the value of a range variable at position x in a Section.

    :param sym: Symbol representing the range variable.
    :param sec: Pointer to the Section.
    :param x: Normalized position along Section (0.0 to 1.0).
    :returns: Value of the range variable at the specified position.

    As with HOC's ``sec.diam(x)``, ``diam`` is first recomputed from the 3-d
    points if they changed, so a read right after :func:`pt3dadd`,
    :func:`pt3dchange` or an ``nseg`` change returns the diameter derived from
    the points. A ``diam`` of 0 or less found then is set to 1e-6, as in HOC,
    and read as 1e-6 without HOC's error, as in :c:func:`nrn_segment_diam_get`.

    **Usage Pattern:**

    Used to read spatially distributed properties such as:
    - ``g_pas``: passive conductance
    - ``m_hh``: sodium channel gating variable
    - ``v``: membrane voltage

    **C Usage:**
    
    .. code-block:: c
            
        // Get membrane voltage
        Symbol* v_sym = nrn_symbol("v");
        double voltage = nrn_rangevar_get(v_sym, soma, 0.5);

    **Python Equivalent:**
    
    .. code-block:: python
    
        # Get membrane voltage
        voltage = soma(0.5).v

.. c:function:: void nrn_rangevar_set(Symbol* sym, Section* sec, double x, double value)

    Set the value of a range variable at position x in a Section.

    :param sym: Symbol representing the range variable.
    :param sec: Pointer to the Section.
    :param x: Normalized position along Section (0.0 to 1.0).
    :param value: Value to set for the range variable.

    As with a HOC or Python assignment, writing ``diam`` updates the section's
    area and 3-d points, and writing ``xraxial`` marks the axial terms for
    recomputation.

    **Usage Pattern:**

    Used to configure biophysical properties of Sections, such as:
    - Setting channel densities
    - Configuring passive properties
    - Initializing membrane voltages

    **C Usage:**
    
    .. code-block:: c
    
        // Set initial voltage
        Symbol* v_sym = nrn_symbol("v");
        nrn_rangevar_set(v_sym, soma, 0.5, -65.0);  // mV

        // Set passive conductance at all segments of dend
        Symbol* g_pas_sym = nrn_symbol("g_pas");
        int nseg = nrn_nseg_get(dend);
        for (int i = 0; i < nseg; i++) {
            double x = (i + 0.5) / nseg;
            nrn_rangevar_set(g_pas_sym, dend, x, 0.001); // 0.001 S/cm²
        }


    **Python Equivalent:**
    
    .. code-block:: python

        # Set initial voltage at the center of the soma
        soma(0.5).v = -65  # mV

        # Set passive conductance at all segments of dend
        for seg in dend:
            seg.g_pas = 0.001  # S/cm²

.. c:function:: int nrn_rangevar_get_nothrow(Symbol* sym, Section* sec, double x, int index, double* value, char* error_msg, size_t error_msg_size)

    Read element ``index`` of a range variable at position ``x``, reporting
    problems as an error instead of raising a HOC error or throwing.

    :param sym: Symbol of the range variable (e.g. ``v``, ``gnabar_hh``, ``xg``).
    :param sec: The section.
    :param x: Normalized position, 0 to 1.
    :param index: Element of an array range variable (e.g. an extracellular
        layer); 0 for a scalar.
    :param value: Receives the value on success.
    :param error_msg: Buffer for the error message.
    :param error_msg_size: Size of ``error_msg``.
    :returns: 0 on success, non-zero on error.

    Errors that :c:func:`nrn_rangevar_get` raises (and that terminate a ctypes
    caller) are returned instead: the mechanism is not inserted at ``x``, a
    ``POINTER`` is not set, the pointer is opaque, ``i_membrane_`` without
    ``cvode.use_fast_imem(1)``, and an index out of range. Unlike
    :c:func:`nrn_rangevar_get`, array elements are selected by ``index`` rather
    than an index on the interpreter stack.

    **C Usage:**

    .. code-block:: c

        double value;
        char err[256];
        if (nrn_rangevar_get_nothrow(nrn_symbol("xg"), soma, 0.5, 1, &value, err, sizeof(err))) {
            fprintf(stderr, "%s\n", err);
        }

.. c:function:: double nrn_rangevar_get_or_nan(Symbol* sym, Section* sec, double x)

    Read a range variable at position ``x`` in one call, like
    :c:func:`nrn_rangevar_get`, but return NaN instead of raising a HOC error
    or throwing when the value cannot be read.

    :param sym: Symbol of the range variable (e.g. ``v``, ``m_hh``).
    :param sec: The section. A deleted section is allowed while the caller
        still holds a reference to it (:c:func:`nrn_section_ref`).
    :param x: Normalized position, 0 to 1.
    :returns: The value, or NaN if it cannot be read.

    A value that can be read is the same as HOC's ``sec.var(x)``,
    :c:func:`nrn_rangevar_get` and :c:func:`nrn_rangevar_get_nothrow` with
    index 0. As there, ``diam`` is first recomputed from the 3-d points if they
    changed. A ``diam`` of 0 or less found then is set to 1e-6, as in HOC, and
    read as 1e-6 without HOC's error.

    NaN is returned for every case :c:func:`nrn_rangevar_get_nothrow` reports
    as an error: ``sym`` is null or not a range variable, ``sec`` is null or
    deleted, ``x`` is outside [0, 1] or NaN, the mechanism is not inserted at
    ``x``, a ``POINTER`` is not set or is opaque, and ``i_membrane_`` without
    ``cvode.use_fast_imem(1)``. For an array range variable it reads element
    0; use :c:func:`nrn_rangevar_get_nothrow` for the others.

    A variable that holds NaN is also returned as NaN. A caller that needs to
    tell the cases apart, or wants the error message, calls
    :c:func:`nrn_rangevar_get_nothrow` only when it gets NaN, so the common
    read stays one call. This suits an interface that cannot catch C++
    exceptions, such as a ``ctypes`` binding.

    **C Usage:**

    .. code-block:: c

        Symbol* v_sym = nrn_symbol("v");
        double v = nrn_rangevar_get_or_nan(v_sym, soma, 0.5);
        if (isnan(v)) {
            char err[256];
            if (nrn_rangevar_get_nothrow(v_sym, soma, 0.5, 0, &v, err, sizeof(err))) {
                fprintf(stderr, "%s\n", err);
            }
        }

.. c:function:: const size_t* nrn_data_change_counter(void)

    The address of a count that goes up each time the storage of range
    variables can move or be freed: a mechanism instance or a node made or
    removed (``insert``, ``uninsert``, point processes, ``nseg`` changes,
    deleting a Section), the storage sorted into a new order (as
    :c:func:`nrn_finitialize` does after such a change), and an optional field
    switched on or off (``cvode.use_fast_imem``). It also goes up when a
    section is connected or disconnected, which can make the node at a
    section's end (``x`` of 0 or 1) another node. A deletion or an ``nseg``
    change counts before anything is freed, so code that runs during it (a
    NetCon's recorded callable) sees a new count. Writing values,
    :c:func:`nrn_finitialize` and ``fadvance`` on an unchanged model leave it as
    it is. The address is the same for the life of the process. The count is a
    plain ``size_t``, not atomic: read it on the thread that changes the model.

    It covers the values of ``v`` and of mechanisms' range variables. It does
    not cover ``diam``, whose writes have side effects, extracellular variables,
    ``i_membrane_``, mechanisms whose values live in an object, or ``POINTER``
    variables, which ``setpointer`` can point at another value without moving
    any storage.

    A caller that took a pointer to one of those values (for example with
    :c:func:`nrn_rangevar_push` and :c:func:`nrn_double_ptr_pop`) can read and
    write through it while the count reads what it read before taking the
    pointer, and takes it again when the count has moved. Reading the count
    through the pointer takes no function call, which matters to a caller for
    whom each call is costly, such as Python's ``ctypes``.

    **C Usage:**

    .. code-block:: c

        const size_t* changes = nrn_data_change_counter();
        size_t seen = *changes;
        nrn_rangevar_push(nrn_symbol("v"), soma, 0.5);
        double* v = nrn_double_ptr_pop();
        // ... while *changes == seen, *v is soma(0.5).v

.. c:function:: double* nrn_rangevar_ptr_or_null(Symbol* sym, Section* sec, double x)

    The address of a range variable's value at ``x``, for use while
    :c:func:`nrn_data_change_counter`'s count stands, or ``NULL`` when there is
    no such address to keep.

    :param sym: Symbol of the range variable (e.g. ``v``, ``m_hh``).
    :param sec: The section. A deleted section is allowed while the caller
        still holds a reference to it (:c:func:`nrn_section_ref`). Without
        one, deleting the Section frees its memory, which a new Section can
        reuse.
    :param x: Normalized position, strictly between 0 and 1.
    :returns: The address, or ``NULL``.

    ``NULL`` is returned for a null or deleted Section, a Section with no
    segment nodes, ``x`` at or outside the ends, a Symbol that is not a range
    variable, a mechanism not inserted at ``x``, and for values outside the
    counted storage or with side effects on write: ``diam``, extracellular
    variables, ``i_membrane_``, ``POINTER`` variables, array variables and
    mechanisms whose values live in an object. It is also ``NULL`` for every
    node of every Section while NEURON frees or allocates the nodes of one, as
    that can run code that calls it: a Python finalizer, or a mechanism's
    ``init``.
    The caller reads those through :c:func:`nrn_rangevar_get_or_nan` or
    :c:func:`nrn_rangevar_get_nothrow`.

    A write through the address is the same as :c:func:`nrn_rangevar_set` for
    the variables it is returned for.

.. c:function:: size_t nrn_kschan_symbol_changes(void)

    How many times a ``KSChan`` has renamed one of its symbols in place
    (:meth:`KSChan.name`, state names) or freed one (:meth:`KSChan.ion`,
    :meth:`KSChan.remove_state`). A caller that keeps a ``Symbol*`` by name
    looks each name up again with :c:func:`nrn_symbol` once the count has moved:
    a kept symbol may now be another mechanism's variable, or freed memory. The
    g/p switch of ``iv_type`` renames ``gmax`` to ``pmax`` in place without
    counting: the symbol stays the same variable.

    .. code-block:: c

        size_t seen = nrn_kschan_symbol_changes();
        Symbol* gmax = nrn_symbol("gmax_kA");  // kept by name
        // ... HOC runs: KSChan.name("kB") ...
        if (nrn_kschan_symbol_changes() != seen) {
            gmax = nrn_symbol("gmax_kA");  // NULL now: the name is gone
            seen = nrn_kschan_symbol_changes();
        }

.. c:function:: int nrn_rangevar_set_nothrow(Symbol* sym, Section* sec, double x, int index, double value, char* error_msg, size_t error_msg_size)

    Write element ``index`` of a range variable at position ``x``, with the same
    checks and error reporting as :c:func:`nrn_rangevar_get_nothrow`. Writing
    ``diam`` or ``xraxial`` updates the section as :c:func:`nrn_rangevar_set` does.

    :returns: 0 on success, non-zero on error.

.. c:function:: int nrn_rangevar_set_all(Symbol* sym, Section* sec, double value, char* error_msg, size_t error_msg_size)

    Set a scalar range variable to ``value`` in every segment of ``sec``, as
    ``sec.gnabar_hh = value`` does in Python and HOC: for ``v``, both end nodes
    too (the end connected to a parent is a node of the parent), and a
    ``diam`` write updates the section's area and 3-d points. One call in place
    of one :c:func:`nrn_rangevar_set_nothrow` per segment.

    Every node to be written is checked first; on error nothing is written and
    the message says what failed. Errors are the variable not being in some
    segment (a mechanism not inserted there, a POINTER not set there), an array
    range variable, ``i_membrane_``, ``diam`` while ``pt3dconst(1)`` is in
    effect (HOC's assignment then writes nothing, Python's writes the middle
    segment only), a node of ``sec`` that an ``nseg`` change in progress has
    freed, and for ``v`` a parent node that is no longer the parent's node at
    the connection. The last two are seen by code run during an ``nseg``
    change, for example by a destructor.

    As in HOC, ``diam`` is written without first recomputing the section's
    geometry, so a ``diam`` of 0 is written without an error and can be
    replaced by a later call.

    :returns: 0 on success, non-zero on error.

    **C Usage:**

    .. code-block:: c

        char err[256];
        if (nrn_rangevar_set_all(nrn_symbol("gnabar_hh"), dend, 0.12, err, sizeof(err))) {
            fprintf(stderr, "%s\n", err);
        }

.. c:function:: int nrn_rangevar_push_nothrow(Symbol* sym, Section* sec, double x, int index, char* error_msg, size_t error_msg_size)

    Push a pointer to element ``index`` of a range variable at position ``x``
    onto the interpreter stack, for a function that takes a pointer argument
    (e.g. ``Vector.record``), with the same checks and error reporting as
    :c:func:`nrn_rangevar_get_nothrow`. Nothing is pushed on error.

    :returns: 0 on success, non-zero on error.

    Unlike :c:func:`nrn_rangevar_push`, which reads an array element's index
    from the interpreter stack, this takes the index as an argument, so it can
    push a pointer to an element of an array such as ``xg`` or a mechanism's
    ``ca[4]``.

    **C Usage:**

    .. code-block:: c

        char err[256];
        Object* vec = nrn_object_new(nrn_symbol("Vector"), 0);
        if (nrn_rangevar_push_nothrow(nrn_symbol("xg"), soma, 0.5, 1, err, sizeof(err))) {
            fprintf(stderr, "%s\n", err);
        } else {
            nrn_method_call(vec, nrn_method_symbol(vec, "record"), 1);
        }

.. c:function:: int nrn_rangevar_handle_str(Symbol* sym, Section* sec, double x, int index, char* buf, size_t size)

    Describe the data handle of element ``index`` of a range variable at
    position ``x``: the text NEURON's Python interface prints for a reference
    such as ``seg._ref_v``, for example
    ``data_handle<double>{Node::field::Voltage row=0/2 val=-65}``. It names the
    storage the value lives in and its row there, which changes with the node
    order (:meth:`ParallelContext.optimize_node_order`). For a ``POINTER``
    variable it describes the handle the pointer holds. The checks are those
    of :c:func:`nrn_rangevar_get_nothrow`.

    :param sym: Range variable symbol.
    :param sec: Pointer to the Section.
    :param x: Normalized position along Section (0.0 to 1.0).
    :param index: Element of an array range variable; 0 for a scalar.
    :param buf: Buffer for the text (truncated to ``size - 1`` characters and
        always terminated), or for the error message on failure. May be ``NULL``
        to only get the length; nothing is written if ``size`` is 0.
    :param size: Size of ``buf``.
    :returns: The length of the full text, not counting the terminating ``'\0'``,
        or -1 on error. If it is ``size`` or more, the text was cut short and
        ``buf`` holds only its first ``size - 1`` characters.

    **C Usage:**

    .. code-block:: c

        char text[128];
        if (nrn_rangevar_handle_str(nrn_symbol("v"), soma, 0.5, 0, text, sizeof(text)) >= 0) {
            printf("%s\n", text);
        }

    **Python Equivalent:**

    .. code-block:: python

        text = str(soma(0.5)._ref_v)

.. c:function:: Object* nrn_segment_nmodlrandom_get(Section* sec, double x, Symbol* sym)

    Wrap a density mechanism's NMODL ``RANDOM`` variable as an
    ``NMODLRandom`` object.

    :param sec: Section containing the density mechanism.
    :param x: Normalized position (0.0 to 1.0) of the mechanism instance.
    :param sym: ``RANDOM`` range-object symbol, such as
        ``nrn_symbol("rng_mechanism")``.
    :returns: A retained ``NMODLRandom`` object, or ``NULL`` for an invalid
        section or position, a null or non-``RANDOM`` symbol, or when the
        mechanism is absent at ``(sec, x)``.

    The returned object shares the mechanism-owned random state. Release the
    retained reference with :c:func:`nrn_object_unref` after use.

.. c:function:: Object* nrn_pntproc_nmodlrandom_get(Object* point_process, Symbol* sym)

    Wrap a point process's NMODL ``RANDOM`` variable as an ``NMODLRandom``
    object.

    :param point_process: Point-process instance owning the random state.
    :param sym: ``RANDOM`` symbol from the point process's symbol table, as
        returned by ``nrn_method_symbol(point_process, "rng")``.
    :returns: A retained ``NMODLRandom`` object, or ``NULL`` if the inputs do
        not identify a located point process and one of its ``RANDOM``
        variables.

    Release the returned reference with :c:func:`nrn_object_unref`. Density and
    point-process RANDOM variables require separate entry points because a
    density instance is identified by ``(sec, x)``, while a point process is
    identified by its object even when several instances share one location.


.. c:function:: int nrn_setpointer_pop(Symbol* pointer_sym, Section* sec, double x, char* error_msg, size_t error_msg_size)

    Wire an NMODL ``POINTER`` variable to the source pointer on top of the stack.

    The source is whatever pointer the caller has pushed, e.g. with
    :c:func:`nrn_rangevar_push`. Pushing the source rather than naming it lets
    this single function accept a pointer obtained any way the stack supports,
    instead of enumerating source kinds. The pushed pointer is consumed (popped)
    even on the error paths, so the stack is left balanced.

    :param pointer_sym: Symbol of the ``POINTER`` range variable to wire (the
        target).
    :param sec: Section of the mechanism instance owning the POINTER.
    :param x: Normalized position (0.0 to 1.0) of that instance.
    :param error_msg: Buffer filled with a message on failure (may be ``NULL``).
    :param error_msg_size: Size of ``error_msg``.
    :returns: 0 on success; nonzero on error, with ``error_msg`` populated when
        ``pointer_sym`` is not a ``POINTER`` variable or its mechanism is not
        present at the target segment.

    This addresses the target by ``(sec, x)``, which identifies a density
    mechanism's single instance at a segment. For a **point process**, where
    several instances may share one location, use
    :c:func:`nrn_pp_setpointer_pop`, which addresses the target by instance
    object instead.

    This is the C-API equivalent of the HOC ``setpointer`` statement and of
    assigning a ``_ref_`` to a POINTER in Python. It stores a data handle to the
    source, so the connection survives internal data reordering.

    **C Usage:**

    .. code-block:: c

        // A density mechanism `cufl` has a POINTER `pv`. Wire dend's instance to
        // read soma(0.5).v instead of its own segment's voltage. A density
        // mechanism has one instance per segment, so (dend, 0.5) names it.
        Symbol* pv = nrn_symbol("pv_cufl");
        Symbol* v = nrn_symbol("v");
        char err[256];
        nrn_rangevar_push(v, soma, 0.5);  // push the source pointer
        if (nrn_setpointer_pop(pv, dend, 0.5, err, sizeof(err))) {
            fprintf(stderr, "setpointer failed: %s\n", err);
        }

    **Python Equivalent:**

    .. code-block:: python

        # cufl is a density mechanism (SUFFIX) with a POINTER pv
        dend(0.5).cufl._ref_pv = soma(0.5)._ref_v

    .. seealso::

        :c:func:`nrn_pp_setpointer_pop`, :c:func:`nrn_rangevar_push`

.. c:function:: int nrn_pp_setpointer_pop(Object* pp, const char* name, char* error_msg, size_t error_msg_size)

    Wire a point process's NMODL ``POINTER`` variable to the source pointer on
    top of the stack.

    This is the point-process counterpart to :c:func:`nrn_setpointer_pop`. A
    point process is addressed by its instance object rather than by ``(sec,
    x)``: several point processes may occupy one location (two half-gaps at one
    segment, say), so the segment alone cannot identify which instance owns the
    ``POINTER`` slot. The ``POINTER`` is named within the point process's own
    symbol table, exactly as in :c:func:`nrn_property_get`.

    As with :c:func:`nrn_setpointer_pop`, the source is whatever pointer the
    caller has pushed (e.g. with :c:func:`nrn_rangevar_push` or
    :c:func:`nrn_property_push`), and it is consumed even on the error paths, so
    the stack is left balanced.

    :param pp: The point process instance whose ``POINTER`` is the target.
    :param name: Name of the ``POINTER`` variable within the point process.
    :param error_msg: Buffer filled with a message on failure (may be ``NULL``).
    :param error_msg_size: Size of ``error_msg``.
    :returns: 0 on success; nonzero on error, with ``error_msg`` populated when
        ``pp`` is not a point process, ``name`` is not one of its ``POINTER``
        variables, or the point process is not located in a section.

    **C Usage:**

    .. code-block:: c

        // Wire a half-gap point process's vgap POINTER to the peer cell's
        // voltage: cell2's membrane potential drives the gap current the
        // HalfGap instance on cell1 computes. A true half gap wires both ways.
        char err[256];
        nrn_rangevar_push(nrn_symbol("v"), cell2, 0.5);  // push the source pointer
        if (nrn_pp_setpointer_pop(halfgap1, "vgap", err, sizeof(err))) {
            fprintf(stderr, "setpointer failed: %s\n", err);
        }

    **Python Equivalent:**

    .. code-block:: python

        # halfgap1 is a POINT_PROCESS instance with a POINTER vgap
        halfgap1._ref_vgap = cell2(0.5)._ref_v

    .. seealso::

        :c:func:`nrn_setpointer_pop`, :c:func:`nrn_property_push`, :c:func:`nrn_rangevar_push`


Functions, objects, and the stack
---------------------------------

Reads and writes of provider-backed object components are dispatched through
per-template hooks registered at runtime, rather than being selected when
NEURON is compiled. An embedding host can therefore supply a provider even in
a build configured with ``NRN_ENABLE_PYTHON=OFF``, without NEURON itself
linking against Python. The legacy Python methods-table callbacks remain a
compatibility fallback for providers that have not installed per-template
hooks. When no provider is registered, ordinary template lookup is unchanged.

.. c:function:: bool nrn_template_set_component_hooks(Symbol* template_sym, nrn_component_func component, nrn_component_asgn_func component_asgn, char* error_msg, size_t error_msg_size)

    Register non-owning provider callbacks for all dynamic components of a HOC
    template. The template symbol must remain valid, and callback code must
    remain loaded while any instance exists. The read callback consumes the
    deferred object frame and pushes exactly one HOC value; the assignment
    callback consumes the typed RHS, available through :c:func:`nrn_stack_type`,
    followed by the component metadata frame. On success each callback returns
    ``NULL``. On failure it returns an error message without changing the HOC
    stack. The returned pointer must remain valid until the call returns
    across the provider boundary; NEURON copies the message before running
    anything else (its own warning and dialog hooks included) and then calls
    ``hoc_execerror``.
    This gives the enclosing :c:func:`nrn_function_call_nothrow` or
    :c:func:`nrn_method_call_nothrow` normal error reporting and stack recovery
    without an exception unwinding through a foreign callback.

    Passing a null template or either callback returns ``false`` and writes a
    diagnostic to ``error_msg`` when space is provided. Registration is
    fail-closed and does not modify the HOC stack.

    The ``nindex``/``isfunc`` arguments preserve HOC method-call information.
    Indexed component access additionally carries an interpreter dimension
    marker; providers should wait for the public ``nrn_ndim_pop`` API before
    advertising indexed components.

.. c:function:: Symbol* nrn_symbol(const char* name)

    Get a symbol by name from NEURON's symbol table. Symbols represent variables,
    functions, mechanisms, and other named entities in NEURON.

    :param name: Name of the symbol to lookup.
    :returns: Pointer to the Symbol object, or NULL if not found.

    **Usage Pattern:**

    Used to access NEURON built-in functions, variables, and mechanisms by name.
    Symbols only need to be looked up once; the returned pointer can be reused.

    **C Usage:**
    
    .. code-block:: c
    
        // Access built-in NEURON functions
        Symbol* finitialize_sym = nrn_symbol("finitialize");
        nrn_double_push(-65.0);  // Push voltage argument
        nrn_function_call(finitialize_sym, 1);  // Initialize membrane voltage
        
        Symbol* fadvance_sym = nrn_symbol("fadvance");
        nrn_function_call(fadvance_sym, 0);  // Advance simulation by one time step

    **Python Equivalent:**
    
    .. code-block:: python
    
        # Access built-in NEURON functions
        n.finitialize(-65)  # Initialize membrane voltage
        n.fadvance()        # Advance simulation by one time step

.. c:function:: void nrn_symbol_push(Symbol* sym)

    Push a symbol onto the HOC execution stack.

    :param sym: Pointer to the symbol to push.

.. c:function:: Symbol* nrn_symbol_pop(void)

    Pop a Symbol from the top of the stack.

    The interpreter puts a Symbol on the stack when accessing an object
    component (reading or assigning ``pyobj.attr``); a binding that unwinds
    such a stack frame uses this to pop the attribute's Symbol. Use
    :c:func:`nrn_stack_type` to confirm the top is a ``STACK_IS_SYM`` entry
    before popping.

    :returns: The Symbol from the top of the stack.

.. c:function:: int nrn_symbol_type(const Symbol* sym)

    Get the type of a symbol (e.g., function, variable, mechanism).

    :param sym: Pointer to the symbol.
    :returns: Integer representing the symbol type.

    **Usage Pattern:**

    Used to determine what kind of entity a symbol represents before
    performing type-specific operations. For example, the MATLAB interface
    uses this as part of dynamically generating the interface.

.. c:function:: int nrn_symbol_subtype(const Symbol* sym)

    Get the subtype of a symbol, providing more detailed classification.

    :param sym: Pointer to the symbol.
    :returns: Integer representing the symbol subtype.

    The meanings of the symbol subtype code depends on the symbol type.
    For example, ``t`` is a built-in double variable and has a different subtype
    than a user-created double variable.

.. c:function:: double* nrn_symbol_dataptr(const Symbol* sym)

    Get a pointer to the storage for a scalar variable, for direct reading and
    writing. This covers built-in ``USERDOUBLE`` scalars such as ``t`` (time) as
    well as runtime scalars created in HOC (e.g. ``x = 42``), whose value lives
    in the top-level object-data array rather than at ``sym->u.pval``.

    :param sym: Pointer to the symbol.
    :returns: A pointer to the variable's storage, or ``NULL`` if ``sym`` is not
              a scalar variable with a data pointer (a null symbol, a function,
              an object, a string, or a section-level property such as ``L`` or
              ``nseg``).

    **Usage Pattern:**

    Provides direct access to variable data for efficient reading/writing.
    e.g., use this for getting/setting the value of ``t`` (time).

.. c:function:: Object* nrn_symbol_object_get(const Symbol* sym)

    Get the object bound to a top-level ``objref``.

    :param sym: Symbol for a top-level ``objref``.
    :returns: The bound object, or ``NULL`` if the objref is nil or ``sym`` is
        not an objref.

    The object is returned *borrowed* -- its reference count is not
    incremented. Call :c:func:`nrn_object_ref` to retain it beyond the next
    assignment to the objref. Complements :c:func:`nrn_symbol_dataptr`, which
    returns ``NULL`` for an objref because it is not a ``double*``.

.. c:function:: bool nrn_symbol_object_set(Symbol* sym, Object* obj)

    Bind an object to a top-level ``objref``.

    :param sym: Symbol for a top-level ``objref``.
    :param obj: The object to bind, or ``NULL`` to make the objref nil.
    :returns: ``true`` on success, ``false`` if ``sym`` is not an objref.

    Follows HOC's assignment reference-counting: the previously bound object is
    released and the new one retained.

.. c:function:: const char* nrn_symbol_str_get(const Symbol* sym)

    Get the string held by a top-level ``strdef``.

    :param sym: Symbol for a top-level ``strdef``.
    :returns: The string, or ``NULL`` if ``sym`` is not a strdef.

.. c:function:: bool nrn_symbol_str_set(Symbol* sym, const char* value)

    Set the string held by a top-level ``strdef``.

    :param sym: Symbol for a top-level ``strdef``.
    :param value: The string to copy in.
    :returns: ``true`` on success, ``false`` if ``sym`` is not a strdef.

    The value is copied into the strdef's storage (the previous string is
    freed).

    **Python Equivalent:**

    .. code-block:: python

        n.s = "cell"     # nrn_symbol_str_set
        name = n.s       # nrn_symbol_str_get
        n.obj = vec      # nrn_symbol_object_set
        bound = n.obj    # nrn_symbol_object_get

.. c:function:: bool nrn_symbol_is_array(const Symbol* sym)

    Check if a symbol represents an array.

    :param sym: Pointer to the symbol.
    :returns: true if the symbol is an array, false otherwise.

    **Usage Pattern:**

    Used to determine if special array access methods are needed.
    For example, :class:`VClamp` objects have an array of ``amp`` values.

.. c:function:: bool nrn_symbol_is_public(const Symbol* sym)

    Check if a member of a class is public.

    :param sym: Symbol of a member, from the class's :c:func:`nrn_symbol_table`
        or from :c:func:`nrn_method_symbol`.
    :returns: ``true`` for a name a HOC template declares ``public`` and for the
        members of built-in classes. ``false`` for a template's other names,
        including those it declares ``external``, and for ``NULL``.

    Python's ``dir(obj)`` lists only public members. Top-level symbols are not
    declared ``public``, so for them the result has no meaning.

.. c:function:: void nrn_double_push(double val)

    Push a double value onto the NEURON execution stack.

    :param val: Double value to push.

    **Usage Pattern:**

    Used when preparing arguments for function/method calls.

.. c:function:: double nrn_double_pop(void)

    Pop a double value from the NEURON stack.

    :returns: Double value from the top of the stack.

    **Usage Pattern:**

    Used to retrieve function/method return values.

.. c:function:: void nrn_double_ptr_push(double* addr)

    Push a pointer to a double onto the stack.

    :param addr: Pointer to double to push.

    **Usage Pattern:**

    Used for passing references to variables that can be modified by functions.
    These pointers can be to variables from NEURON or to local variables.

.. c:function:: double* nrn_double_ptr_pop(void)

    Pop a pointer to a double from the stack.

    :returns: Pointer to double from the top of the stack.

    .. warning::

        Using pointers risks dereferencing invalid memory if the pointer is not valid.
        Prefer other strategies for memory safety.

.. c:function:: nrn_DoubleHandle* nrn_double_handle_new(Symbol* sym, Section* sec, double x, int index)

    A handle to a range variable's value that the caller keeps. A handle is what
    NEURON's Python interface holds for ``seg._ref_v``: it follows the value when
    NEURON moves its storage (``finitialize`` sorts it, an ``insert`` grows it), and
    it reports that the value is gone once its storage is freed, where a ``double*``
    would point at memory that is now another variable's or nobody's. It does not
    keep the section, node or mechanism alive.

    :param sym: Symbol of the range variable (e.g. ``v``, ``gnabar_hh``).
    :param sec: The section. A deleted section is allowed while the caller
        still holds a reference to it (:c:func:`nrn_section_ref`).
    :param x: Normalized position along the section, from 0 to 1.
    :param index: Element of an array variable, 0 for a scalar.
    :returns: A new handle, to be released with :c:func:`nrn_double_handle_free`.
        ``NULL`` if there is no such value: ``sym`` is not a range variable, the
        section was deleted, ``x`` or ``index`` is out of range, the mechanism is not
        inserted at ``x``, a ``POINTER`` is not set, or ``i_membrane_`` without
        ``cvode.use_fast_imem(1)``. Also ``NULL`` if there is no memory for the
        handle, and for every node of every section while NEURON frees or allocates
        the nodes of one, as that can run code that calls this: a Python
        finalizer, or a mechanism's ``init``.

    None of these is a HOC error. The one thing that is reported as one, before
    ``NULL`` is returned, is a loop of connected sections, which NEURON finds when it
    sets up the tree to look up ``v``, ``i_membrane_`` or an ``extracellular``
    variable at an end of a section.

    ``v`` at ``x`` = 0 of a connected section is the voltage of the parent's node it
    is connected to, so that handle lives as long as the parent's node.

    For a ``POINTER`` variable the handle is to the value it points to now. A handle
    to ``diam`` does not derive the diameters from 3-D points that were just added;
    :c:func:`nrn_rangevar_get` does, and the handle then reads the result.

    A handle to storage NEURON does not track, such as the extracellular
    ``vext``, keeps the address it was given and has no lifetime:
    :c:func:`nrn_double_handle_ptr` returns it for as long as the handle exists, as
    a ``_ref_`` does in Python. The caller ties such a handle to the lifetime of
    what owns the storage. In a section without ``extracellular`` that has a child
    with it, ``vext`` is a placeholder that reads 0 and does not keep a write.

    **C Usage:**

    .. code-block:: c

        nrn_DoubleHandle* h = nrn_double_handle_new(nrn_symbol("v"), soma, 0.5, 0);

    **Python Equivalent:**

    .. code-block:: python

        ref = soma(0.5)._ref_v

.. c:function:: double* nrn_double_handle_ptr(nrn_DoubleHandle* h)

    The current address of the value ``h`` refers to, for reading and writing.

    :param h: A handle from :c:func:`nrn_double_handle_new`.
    :returns: The address, or ``NULL`` once the value's storage is gone (the
        mechanism was uninserted, the node was freed by an ``nseg`` change, the
        section was deleted), and also for a ``NULL`` ``h``. A
        value that is ``NaN`` is not gone: its address is not ``NULL``.

    The address can change when NEURON moves its storage. It stays valid while the
    count at :c:func:`nrn_data_change_counter` is unchanged; when the count has
    moved, call this again. A caller can therefore keep the address and the count
    it saw, and read through the address without a function call until the count
    changes.

    A write through the address only stores the number. For a variable whose
    assignment does more, such as ``diam``, use :c:func:`nrn_rangevar_set`.

    **C Usage:**

    .. code-block:: c

        const size_t* changes = nrn_data_change_counter();
        size_t seen = *changes;
        double* p = nrn_double_handle_ptr(h);
        // ... while p is not NULL and *changes == seen, *p is soma(0.5).v
        if (*changes != seen) {
            p = nrn_double_handle_ptr(h);
            seen = *changes;
        }

.. c:function:: bool nrn_double_handle_push(nrn_DoubleHandle* h)

    Push the handle itself onto the stack, for a function that takes a pointer
    argument and keeps it (``Vector.record``, ``Vector.play``, ``NetCon``). What
    that function keeps is a handle too, so it keeps following the value when
    NEURON moves its storage.

    :param h: A handle from :c:func:`nrn_double_handle_new`.
    :returns: ``true`` on success. ``false``, with nothing pushed, once the value's
        storage is gone (as NEURON refuses a dead pointer before a call), for a
        ``NULL`` ``h`` or if the stack is full. A push is undone with
        :c:func:`nrn_double_ptr_pop`.

    Pushing copies the handle. What the called function keeps is its own copy, so
    freeing ``h`` afterwards does not affect it, and it does not keep ``h`` alive.

    **C Usage:**

    .. code-block:: c

        Object* vec = nrn_object_new(nrn_symbol("Vector"), 0);
        if (nrn_double_handle_push(h)) {
            nrn_method_call(vec, nrn_method_symbol(vec, "record"), 1);
            nrn_object_unref(nrn_object_pop());  // record returns the vector
        }

.. c:function:: void nrn_double_handle_free(nrn_DoubleHandle* h)

    Release a handle. This never reads or writes the model, so it is safe in a
    finalizer, in a function that NEURON called back into, while a section's
    storage is being freed and after the model is gone at exit. ``NULL`` is
    accepted.

    :param h: A handle from :c:func:`nrn_double_handle_new`, or ``NULL``.

.. c:function:: void nrn_str_push(char** str)

    Push a string onto the stack.

    :param str: Pointer to string pointer to push.

    **C++ Usage:**

    .. code-block:: C++

        // Load stdrun.hoc using the NEURON API
        std::string filename = "stdrun.hoc";
        char* cstr = const_cast<char*>(filename.c_str());
        nrn_str_push(&cstr);
        Symbol* load_file_sym = nrn_symbol("load_file");
        nrn_function_call(load_file_sym, 1);
    
    **Python Equivalent:**

    .. code-block:: python
    
        # Load stdrun.hoc using the NEURON API (Python version)
        n.load_file("stdrun.hoc")

.. c:function:: char** nrn_str_pop(void)

    Pop a string from the stack.

    :returns: Pointer to string pointer from the top of the stack.

    **Usage Pattern:**

    Used to retrieve function/method return values.

.. c:function:: void nrn_int_push(int i)

    Push an integer onto the stack.

    :param i: Integer value to push.

    .. warning::

        Most NEURON functions expect doubles not ints and may fail if an int is pushed instead.

.. c:function:: int nrn_int_pop(void)

    Pop an integer or array-dimension marker from the stack.

    :returns: Integer value from the top of the stack.

    **Usage Pattern:**

    Used to retrieve function/method return values.

    Indexed object-component access places an internal array-dimension marker
    on the stack. :c:func:`nrn_int_pop` returns its dimension count through the
    same API used for an ordinary integer.

    .. warning::

        Most NEURON functions when accessed through the API return doubles not ints and may fail if an int is pushed instead.
        This is true even for functions that return an integer value in Python.

.. c:function:: void nrn_object_push(Object* obj)

    Push an object onto the stack.

    :param obj: Pointer to object to push.

    **Usage Pattern:**

    Used when passing objects as arguments to functions or methods. The callee
    receives the object by value; if the callee's argument was not declared as
    an ``objref`` and it tries to assign to it (``$oN = ...``), HOC raises an
    error. To pass an object reference a callee can assign back into, use
    :c:func:`nrn_object_ptr_push`.

.. c:function:: void nrn_object_ptr_push(Object** obj_ref)

    Push a writable object-reference slot onto the stack.

    :param obj_ref: Address of the caller's ``Object*`` slot.

    Unlike :c:func:`nrn_object_push`, which pushes an object by value, this
    pushes the *slot* holding the object. When the callee assigns to the
    matching ``$oN`` argument, the assignment writes back through the slot and
    updates ``*obj_ref`` in place. This is the out-parameter form used by the
    ``h.ref(obj)`` idiom, where a function returns a value by storing it in a
    caller-supplied object reference. ("ptr", as in :c:func:`nrn_double_ptr_push`,
    is the pushed-pointer naming; the "ref" in :c:func:`nrn_object_ref` is
    reference counting.)

    **Usage Pattern:**

    .. code-block:: c

        // proc setit() { $o1 = new Vector(3) }
        Object* slot = nullptr;
        nrn_object_ptr_push(&slot);
        nrn_function_call(nrn_symbol("setit"), 1);
        // slot now points to the newly created Vector; unref when done.
        nrn_object_unref(slot);

    .. seealso::

        :c:func:`nrn_object_push`,
        :c:func:`nrn_object_unref`

.. c:function:: Object* nrn_object_pop(void)

    Pop an object from the stack.

    Returns ``NULL`` for a nil object reference (an unset ``objref``) rather than
    crashing, so it is safe to use when unwinding a stack that may carry a nil
    object -- for example a HOC-to-Python write-back whose right-hand side is an
    unset ``objref``.

    :returns: Pointer to the object from the top of the stack, or ``NULL`` if it
        is a nil object reference.

    **Usage Pattern:**

    Used to retrieve function/method return values. Use :c:func:`nrn_stack_type` to check the type
    before popping, or use the type of the function/method to know the expected return type in
    advance. A non-``NULL`` result is reference-counted and should be released with
    :c:func:`nrn_object_unref` when no longer needed.

.. c:function:: nrn_stack_types_t nrn_stack_type(void)

    Get the type of the value on top of the stack without removing it.
    Both ordinary integers and array-dimension markers are reported as
    ``STACK_IS_INT`` and can be consumed with :c:func:`nrn_int_pop`.

    :returns: Enumeration value indicating the stack top type.

    **Usage Pattern:**

    Used for type checking before popping values to ensure correct handling.

    .. seealso::
    
        :c:func:`nrn_stack_type_name`, 
        :c:func:`nrn_double_pop`,
        :c:func:`nrn_double_ptr_pop`,
        :c:func:`nrn_int_pop`,
        :c:func:`nrn_object_pop`,
        :c:func:`nrn_str_pop`

.. c:function:: char const* nrn_stack_type_name(nrn_stack_types_t id)

    Get the name of a stack type as a human-readable string.

    :param id: Stack type enumeration value.
    :returns: String representation of the stack type.


.. c:function:: Object* nrn_object_new(Symbol* sym, int narg)

    Create a new object instance of the type represented by the symbol.

    :param sym: Symbol representing the object class/type.
    :param narg: Number of constructor arguments on the stack.
    :returns: Pointer to the newly created object.

    **Usage Pattern:**

    Used to instantiate NEURON objects like :class:`Vector`, :class:`NetCon`, :class:`SEClamp`, etc.
    Constructor arguments must be pushed onto the stack before calling.

    **C Usage:**
    
    .. code-block:: c
    
        // Create NEURON Vector with 100 elements
        Symbol* vec_sym = nrn_symbol("Vector");
        nrn_double_push(100);
        Object* vec = nrn_object_new(vec_sym, 1);
        
        // Create current clamp at soma
        Symbol* iclamp_sym = nrn_symbol("IClamp");
        nrn_section_push(soma);          // specify the section separately
        nrn_double_push(0.0);            // Push location (0.0)
        Object* iclamp = nrn_object_new(iclamp_sym, 2);
        nrn_section_pop();

    **Python Equivalent:**
    
    .. code-block:: python
    
        # Create NEURON objects
        vec = n.Vector(100)           # Vector with 100 elements
        iclamp = n.IClamp(soma(0))    # Current clamp at soma

.. c:function:: Object* nrn_object_new_wrap(Symbol* sym, void* cpp_object)

    Wrap an existing C++ payload as an object of a C++ class.

    :param sym: Symbol for a C++ (``CPLUSOBJECT``) class/template.
    :param cpp_object: The backing C++ pointer to store as the object's
        ``this_pointer``, or ``NULL`` to construct an unbacked instance to fill
        in later.
    :returns: The new object, with reference count 0.

    Unlike :c:func:`nrn_object_new`, which runs the HOC constructor and consumes
    arguments from the stack, this backs the new object directly with a pointer
    the caller already holds. It is the primitive behind wrapping a foreign C++
    object (for example a Python object or an NMODL ``RANDOM`` state) as a HOC
    object. The returned object has reference count 0; call
    :c:func:`nrn_object_ref` to keep it alive.

    .. seealso::

        :c:func:`nrn_object_new`,
        :c:func:`nrn_object_ref`

.. c:function:: int nrn_object_new_nothrow(Symbol* sym, int narg, Object** result, char* error_msg, size_t error_msg_size)

    Create a new object, reporting a constructor error instead of throwing.

    :param sym: Symbol representing the object class/type.
    :param narg: Number of constructor arguments on the stack.
    :param result: Set to the new object on success, or ``NULL`` on error.
    :param error_msg: Buffer filled with a message on error (may be ``NULL``).
    :param error_msg_size: Size of ``error_msg``.
    :returns: 0 on success, nonzero if the HOC constructor errored.

    Like :c:func:`nrn_object_new`, but a constructor error (bad arguments, a
    failing ``INITIAL``, etc.) is caught and reported rather than thrown as a
    C++ exception, so a non-C++ caller (ctypes, MATLAB, ...) does not have an
    exception cross the call boundary. This is the constructor counterpart of
    :c:func:`nrn_function_call_nothrow` and :c:func:`nrn_method_call_nothrow`.
    The interpreter stack is restored if construction fails.

    .. seealso::

        :c:func:`nrn_object_new`,
        :c:func:`nrn_function_call_nothrow`

.. c:function:: Symbol* nrn_method_symbol(const Object* obj, const char* name)

    Get a method symbol from an object by name.

    :param obj: Pointer to the object.
    :param name: Name of the method to lookup.
    :returns: Pointer to the method symbol, or NULL if not found.

    **Usage Pattern:**

    Used to access object methods dynamically; essential for method calls.
    See :c:func:`nrn_method_call` for an example.

.. c:function:: void nrn_method_call(Object* obj, Symbol* method_sym, int narg)

    Call a method on a NEURON object.

    :param obj: Pointer to the object.
    :param method_sym: Symbol representing the method to call.
    :param narg: Number of arguments on the stack.

    **Usage Pattern:**

    Used to invoke object methods. Arguments must be pushed onto the stack
    before calling. Return values (if any) are left on the stack.

    **C Usage:**
    
    .. code-block:: c
    
        // Resize vector to 200 elements
        Symbol* resize_method = nrn_method_symbol(vec, "resize");
        nrn_double_push(200);
        nrn_method_call(vec, resize_method, 1);
        Object* returned_obj = nrn_object_pop();
        
        // Fill vector with zeros
        Symbol* fill_method = nrn_method_symbol(vec, "fill");
        nrn_double_push(0.0);
        nrn_method_call(vec, fill_method, 1);
        Object* returned_obj2 = nrn_object_pop();
        
        // Get vector size
        Symbol* size_method = nrn_method_symbol(vec, "size");
        nrn_method_call(vec, size_method, 0);
        double length = nrn_double_pop();

    **Python Equivalent:**
    
    .. code-block:: python
    
        vec.resize(200)     # Resize vector to 200 elements
        vec.fill(0)         # Fill vector with zeros
        length = vec.size() # Get vector size

    .. warning::

        This function raises a C++ exception on error which cannot be
        caught in pure C. An exception-free variant for use in C is
        :func:`nrn_method_call_nothrow`.

.. c:function:: void nrn_function_call(Symbol* sym, int narg)

    Call a function by symbol.

    :param sym: Symbol representing the function to call.
    :param narg: Number of arguments on the stack.

    **Usage Pattern:**

    Used to call global functions and built-in NEURON functions.
    Arguments must be prepared on the stack before calling.

    **C Usage:**

    .. code-block:: c

        // Call finitialize(-65)
        Symbol* finitialize_sym = nrn_symbol("finitialize");
        nrn_double_push(-65.0);  // Push argument
        nrn_function_call(finitialize_sym, 1);

    .. code-block:: c

        // Call fadvance()
        Symbol* fadvance_sym = nrn_symbol("fadvance");
        nrn_function_call(fadvance_sym, 0);

    **Python Equivalent:**

    .. code-block:: python

        n.finitialize(-65)  # Initialize membrane voltage
        n.fadvance()        # Advance simulation by one time step
    
    .. warning::

        This function raises a C++ exception on error which cannot be
        caught in pure C. An exception-free variant for use in C is
        :func:`nrn_function_call_nothrow`.

.. c:function:: int nrn_method_call_nothrow(Object* obj, Symbol* method_sym, int narg, char* error_msg, size_t error_msg_size)

    Call a method on a NEURON object without throwing exceptions.

    :param obj: Pointer to the object.
    :param method_sym: Symbol representing the method to call.
    :param narg: Number of arguments on the stack.
    :param error_msg: Buffer to store error message if call fails.
    :param error_msg_size: Size of the error message buffer.
    :returns: 0 on success, non-zero on error.

    **Usage Pattern:**

    Used to invoke object methods with error handling. Arguments must be pushed onto the stack
    before calling. Return values (if any) are left on the stack. Unlike :c:func:`nrn_method_call`,
    this function returns an error code instead of throwing exceptions, making it suitable for
    use in pure C code or via ``ctypes``.

    Before returning, on success or error, the call releases any temporary object
    HOC kept alive while evaluating it (for example the copy in ``vec.c.x[0]``),
    as NEURON's Python interface does after each call. The return value keeps its
    own reference.

    **C Usage:**
    
    .. code-block:: c
    
        char error_buffer[256];
        
        // Resize vector to 200 elements
        Symbol* resize_method = nrn_method_symbol(vec, "resize");
        nrn_double_push(200);
        int result = nrn_method_call_nothrow(vec, resize_method, 1, 
                                             error_buffer, sizeof(error_buffer));
        if (result != 0) {
            fprintf(stderr, "Resize failed: %s\n", error_buffer);
            return -1;
        }
        Object* returned_obj = nrn_object_pop();
        
        // Fill vector with zeros
        Symbol* fill_method = nrn_method_symbol(vec, "fill");
        nrn_double_push(0.0);
        result = nrn_method_call_nothrow(vec, fill_method, 1, 
                                         error_buffer, sizeof(error_buffer));
        if (result != 0) {
            fprintf(stderr, "Fill failed: %s\n", error_buffer);
            return -1;
        }
        Object* returned_obj2 = nrn_object_pop();
        
        // Get vector size
        Symbol* size_method = nrn_method_symbol(vec, "size");
        result = nrn_method_call_nothrow(vec, size_method, 0, 
                                         error_buffer, sizeof(error_buffer));
        if (result != 0) {
            fprintf(stderr, "Size method failed: %s\n", error_buffer);
            return -1;
        }
        double length = nrn_double_pop();

    **Python Equivalent:**
    
    .. code-block:: python
    
        vec.resize(200)     # Resize vector to 200 elements
        vec.fill(0)         # Fill vector with zeros
        length = vec.size() # Get vector size

.. c:function:: int nrn_function_call_nothrow(Symbol* sym, int narg, char* error_msg, size_t error_msg_size)

    Call a function by symbol without throwing exceptions.

    :param sym: Symbol representing the function to call.
    :param narg: Number of arguments on the stack.
    :param error_msg: Buffer to store error message if call fails.
    :param error_msg_size: Size of the error message buffer.
    :returns: 0 on success, non-zero on error.

    **Usage Pattern:**

    Used to call global functions and built-in NEURON functions with error handling.
    Arguments must be prepared on the stack before calling. Unlike :c:func:`nrn_function_call`,
    this function returns an error code instead of throwing exceptions, making it suitable for
    use in pure C code or via ``ctypes``.

    Before returning, on success or error, the call releases any temporary object
    HOC kept alive while evaluating it (for example the copy in ``vec.c.x[0]``),
    as NEURON's Python interface does after each call. The return value keeps its
    own reference.

    **C Usage:**

    .. code-block:: c

        char error_buffer[256];
        
        // Call finitialize(-65)
        Symbol* finitialize_sym = nrn_symbol("finitialize");
        nrn_double_push(-65.0);  // Push argument
        int result = nrn_function_call_nothrow(finitialize_sym, 1, 
                                               error_buffer, sizeof(error_buffer));
        if (result != 0) {
            fprintf(stderr, "finitialize failed: %s\n", error_buffer);
            return -1;
        }

    .. code-block:: c

        // Call fadvance()
        Symbol* fadvance_sym = nrn_symbol("fadvance");
        result = nrn_function_call_nothrow(fadvance_sym, 0, 
                                           error_buffer, sizeof(error_buffer));
        if (result != 0) {
            fprintf(stderr, "fadvance failed: %s\n", error_buffer);
            return -1;
        }

    **Python Equivalent:**

    .. code-block:: python

        n.finitialize(-65)  # Initialize membrane voltage
        n.fadvance()        # Advance simulation by one time step

.. c:function:: void nrn_object_ref(Object* obj)

    Increment the reference count of an object.

    :param obj: Pointer to the object.

    **Usage Pattern:**

    Used for memory management. When storing object pointers, increment
    the reference count to prevent premature deletion. Decrement when done.

    .. note::

        Objects are automatically deleted when their reference count reaches zero.
        Always match ``nrn_object_ref()`` with a corresponding ``nrn_object_unref()`` call
        to prevent memory leaks.
    
    .. seealso::
    
        :c:func:`nrn_object_unref`

.. c:function:: void nrn_object_unref(Object* obj)

    Decrement the reference count of an object. When the count reaches zero,
    the object is automatically deleted.

    :param obj: Pointer to the object.

    **Usage Pattern:**

    Used for memory management. Always match with previous ``nrn_object_ref()``
    calls to prevent segmentation faults from premature deletion.

    .. seealso::

        :c:func:`nrn_object_ref`

.. c:function:: char const* nrn_class_name(const Object* obj)

    Get the class name of an object.

    :param obj: Pointer to the object.
    :returns: String containing the class name.

    **Usage Pattern:**

    Used for type identification, debugging, and polymorphic operations.

    **C Usage:**
    
    .. code-block:: c
    
        const char* class_name = nrn_class_name(obj);

    **Python Equivalent:**
    
    .. code-block:: python
    
        class_name = obj.hname().split('[')[0]

.. c:function:: bool nrn_prop_exists(const Object* obj)

    Check if properties exist for an object. Properties might not exist if the object
    is a point process that has not been placed into a Section.

    :param obj: Pointer to the object.
    :returns: true if the object has properties, false otherwise.

    **Usage Pattern:**

    Used for validation before attempting property access operations (getting/setting).
    Attempting to access properties (e.g., an :class:`IClamp` object's ``amp``) of a point process
    that has not been placed into a Section will result in a segmentation fault (so check with this
    function first).

.. c:function:: double nrn_distance(Section* sec0, double x0, Section* sec1, double x1)

    Compute the distance between two points in potentially different sections along the neuron.
    This calculates the path length through the dendritic tree between the specified points.

    :param sec0: Pointer to the first Section.
    :param x0: Normalized position in first Section (0.0 to 1.0).
    :param sec1: Pointer to the second Section.
    :param x1: Normalized position in second Section (0.0 to 1.0).
    :returns: Distance in microns along the morphological path.

    **Usage Pattern:**

    Used for spatial analysis, determining non-uniform ion channel conductances (e.g., in
    CA1 Pyramidal neurons the A current might increase with distance from the soma),
    calculating electrotonic distance, or determining
    the morphological distance between synapses and recording sites.

    **C Usage:**
    
    .. code-block:: c
    
        // Calculate distance from soma center to dendrite tip
        double dist = nrn_distance(soma, 0.5, dendrite, 1.0);

    **Python Equivalent:**
    
    .. code-block:: python
    
        # Calculate distance from soma center to dendrite tip
        dist = n.distance(soma(0.5), dendrite(1.0))
    

    .. note::

        This function exists to avoid having to set a global reference point when using
        :func:`distance`.

Shape Plot
----------

.. c:function:: ShapePlotInterface* nrn_get_plotshape_interface(Object* ps)

    Get the shape plot interface from a PlotShape object. This provides access
    to the internal plotting data and configuration.

    :param ps: Pointer to a PlotShape object.
    :returns: Pointer to the ShapePlotInterface.

    **Usage Pattern:**

    Used by plotting functions to extract morphological and variable
    data for visualization. The specific data may be queried with other functions,
    described below.

    **C Usage:**
    
    .. code-block:: c
    
        Symbol* plotshape_sym = nrn_symbol("PlotShape");
        Object* ps = nrn_object_new(plotshape_sym, 0);
        
        // Set variable to plot
        char const* var_name = "v";
        Symbol* variable_method = nrn_method_symbol(ps, "variable");
        nrn_str_push((char**)&var_name);
        nrn_method_call(ps, variable_method, 1);
        
        // Extract plot data
        ShapePlotInterface* spi = nrn_get_plotshape_interface(ps);

    **Python Equivalent:**
    
    .. code-block:: python
    
        ps = n.PlotShape(False)
        ps.variable('v')     # Set variable to plot
        # Data extraction would need custom implementation

.. c:function:: Object* nrn_get_plotshape_section_list(ShapePlotInterface* spi)

    Get the Section list from a shape plot interface.

    :param spi: Pointer to the ShapePlotInterface.
    :returns: Pointer to the Object representing the Section list.

    .. seealso::

        :c:func:`nrn_sectionlist_data`

.. c:function:: const char* nrn_get_plotshape_varname(ShapePlotInterface* spi)

    Get the variable name used in a shape plot.

    :param spi: Pointer to the ShapePlotInterface.
    :returns: String containing the variable name.

.. c:function:: float nrn_get_plotshape_low(ShapePlotInterface* spi)

    Get the lower bound for color scaling in a shape plot.

    :param spi: Pointer to the ShapePlotInterface.
    :returns: Lower bound value for color mapping.

.. c:function:: float nrn_get_plotshape_high(ShapePlotInterface* spi)

    Get the upper bound for color scaling in a shape plot.

    :param spi: Pointer to the ShapePlotInterface.
    :returns: Upper bound value for color mapping.


Miscellaneous
-------------

.. c:function:: int nrn_hoc_call(char const* command)

    Execute a HOC command string. HOC is NEURON's built-in scripting language.

    :param command: Null-terminated string containing the HOC command.
    :returns: 0 on success, 1 when the top-level interpreter catches an error.

    Top-level error recovery releases interpreter frames and temporary objects,
    then removes operands left by the failed command back to the entry stack
    depth. Repeated runtime errors therefore do not accumulate operand-stack
    entries. When called within an existing interpreter exception boundary,
    errors continue to propagate to that enclosing boundary.

    **Usage Pattern:**

    Provides a way to execute arbitrary NEURON/HOC commands from C code.
    Useful for operations not directly exposed through the C API.

    **C Usage:**
    
    .. code-block:: c
    
        nrn_hoc_call("topology()");           // Display topology
        nrn_hoc_call("forall psection()");    // Print all sections
        nrn_hoc_call("celsius = 37");         // Set temperature

    **Python Equivalent:**
    
    .. code-block:: python
    
        n('topology()')           # Display topology
        n('forall psection()')    # Print all sections
        n.celsius = 37            # Set temperature

    .. note::

        When constructing language bindings for NEURON, support for ``nrn_hoc_call`` is an
        important function, because it allows you to see the effects of each newly added
        feature and it provides a validation comparison.

.. c:function:: SectionListIterator* nrn_sectionlist_iterator_new(nrn_Item* my_sectionlist)

    Create a new Section list iterator for traversing a list of sections.

    :param my_sectionlist: Pointer to the Section list data.
    :returns: Pointer to the new SectionListIterator.

    **Usage Pattern:**

    Used to iterate over collections of sections efficiently. Essential for
    operations that need to process all sections or subsets.

    See :c:func:`nrn_allsec` for an example of iterating over all sections.

.. c:function:: void nrn_sectionlist_iterator_free(SectionListIterator* sl)

    Free a Section list iterator and release associated resources.

    :param sl: Pointer to the SectionListIterator to free.

    **Usage Pattern:**

    Always call after finishing Section list iteration to prevent memory leaks.

    See :c:func:`nrn_allsec` for an example of iterating over all sections.

.. c:function:: Section* nrn_sectionlist_iterator_next(SectionListIterator* sl)

    Get the next Section from a Section list iterator.

    :param sl: Pointer to the SectionListIterator.
    :returns: Pointer to the next Section, or NULL if no active sections are left.

    **Usage Pattern:**

    Used in loops to process each Section in a list sequentially. It returns
    NULL at the end of the list, so the loop needs no other check.

    A deleted section in a SectionList is skipped and dropped from the list,
    along with the list's reference to it. If that was the last reference the
    Section is freed, so call :c:func:`nrn_section_ref` to keep a ``Section*``
    across iterations.

    The loop may delete the Section just returned, or remove it from the list,
    but not a Section it hasn't reached yet: deleting a section frees its item
    in :c:func:`nrn_allsec`'s list, removing one frees its item in a
    SectionList, and the iterator may already point at that item.

    See :c:func:`nrn_allsec` for an example of iterating over all sections.

.. c:function:: int nrn_sectionlist_iterator_done(SectionListIterator* sl)

    Check if the Section list iterator has finished iterating.

    .. note::

        A loop does not need this. :c:func:`nrn_sectionlist_iterator_next`
        returns NULL at the end of the list, so checking its result is enough:
        see :c:func:`nrn_allsec` for the loop. This function is kept for
        existing code.

    :param sl: Pointer to the SectionListIterator.
    :returns: Non-zero at the end of the list, 0 otherwise.

    It does not look past deleted sections, so when only deleted sections are
    left it returns 0 and :c:func:`nrn_sectionlist_iterator_next` returns NULL.

.. c:function:: SymbolTableIterator* nrn_symbol_table_iterator_new(Symlist* my_symbol_table)

    Create a new symbol table iterator for traversing symbols.

    :param my_symbol_table: Pointer to the symbol table.
    :returns: Pointer to the new SymbolTableIterator.

    **Usage Pattern:**

    Used to iterate over NEURON's symbol tables to discover available
    functions, variables, and mechanisms. This allows language bindings to dynamically
    discover the NEURON interface, including user-defined functions added during runtime.

    **C++ Usage:**

    .. code-block:: C++
    
        // Retrieve the global and top-level symbol tables
        auto global_symtable = nrn_global_symbol_table();
        auto top_level_symtable = nrn_top_level_symbol_table();
        std::string result;

        // Iterate over both symbol tables
        for (auto symtable : {global_symtable, top_level_symtable}) {
            // Create an iterator for the current symbol table
            auto iter = nrn_symbol_table_iterator_new(symtable);

            // Loop through all symbols in the table
            while (!nrn_symbol_table_iterator_done(iter)) {
                // Get symbol
                Symbol* sym = nrn_symbol_table_iterator_next(iter);

                // Retrieve the symbol name and its type/subtype
                const char* name = nrn_symbol_name(sym);
                int type = nrn_symbol_type(sym);
                int subtype = nrn_symbol_subtype(sym);

                std::cout << "Symbol: " << name 
                        << ", Type: " << type 
                        << ", Subtype: " << subtype << std::endl;
            }

            // Free the iterator after use
            nrn_symbol_table_iterator_free(iter);
        }


    .. seealso::

        :c:func:`nrn_global_symbol_table`, :c:func:`nrn_top_level_symbol_table`

.. c:function:: void nrn_symbol_table_iterator_free(SymbolTableIterator* st)

    Free a symbol table iterator.

    :param st: Pointer to the SymbolTableIterator to free.

    See :c:func:`nrn_symbol_table_iterator_new` for example usage.

.. c:function:: Symbol* nrn_symbol_table_iterator_next(SymbolTableIterator* st)

    Get the next symbol from a symbol table iterator.

    :param st: Pointer to the SymbolTableIterator.
    :returns: Pointer to the next Symbol.

    Be sure to check with :c:func:`nrn_symbol_table_iterator_done` before calling;
    this does not return NULL when done.

    See :c:func:`nrn_symbol_table_iterator_new` for example usage.


.. c:function:: int nrn_symbol_table_iterator_done(SymbolTableIterator* st)

    Check if the symbol table iterator has finished iterating.

    :param st: Pointer to the SymbolTableIterator.
    :returns: Non-zero if iteration is complete, 0 otherwise.

    See :c:func:`nrn_symbol_table_iterator_new` for example usage.

.. c:function:: int nrn_vector_capacity(const Object* vec)

    Get the number of elements in a Vector, as :meth:`Vector.size` does. Despite
    the name, this is not the space set by :meth:`Vector.buffer_size`.

    :param vec: Pointer to the Vector object.
    :returns: Number of elements.

    **Usage Pattern:**

    Used for memory management and optimization when working with vectors.

.. c:function:: double* nrn_vector_data(Object* vec)

    Get direct access to the data array of a vector object.

    :param vec: Pointer to the Vector object.
    :returns: Pointer to the internal data array.

    **Usage Pattern:**

    Provides efficient access to vector data for bulk operations without
    going through the object interface.

    In language bindings, it may be possible to use this pointer to create
    a more native view into the data (e.g., in Python, a numpy array can be
    initialized from a pointer and a size, so the numpy array can directly
    be used to work with the Vector's data).

    **C Usage:**
    
    .. code-block:: c
    
        double* vec_data = nrn_vector_data(vec);  // Get vector data pointer

        // directly access elements
        for (int i = 0; i < 100; i++) {
            vec_data[i] = i * 0.1;  // Set values
        }

.. c:function:: const size_t* nrn_vector_change_counter(Object* vec)

    The address of a count, kept by the Vector, that goes up each time the
    Vector's size changes or its data may have moved: a resize, an append or
    insert, a record or ``buffer_size`` call, and the operations that swap in
    new storage. Writing an element leaves it as it is. The address is valid
    while the Vector exists. The count is a plain ``size_t``, not atomic: read
    it on the thread that changes the Vector.

    :param vec: Pointer to the Vector object.
    :returns: Address of the Vector's change count.

    A caller that keeps the pointer from :c:func:`nrn_vector_data` and the
    size can use them while the count reads what it read when it took them, and
    takes them again when it has moved. Reading the count through the pointer
    takes no function call, which matters to a caller for whom each call is
    costly, such as Python's ``ctypes``.

    **C Usage:**

    .. code-block:: c

        const size_t* changes = nrn_vector_change_counter(vec);
        size_t seen = *changes;
        double* data = nrn_vector_data(vec);
        int n = nrn_vector_capacity(vec);
        // While *changes == seen, data[0] to data[n - 1] are the Vector's elements.

.. c:function:: double nrn_property_get(const Object* obj, const char* name)

    Get a property value from an object by name.

    :param obj: Pointer to the object.
    :param name: Name of the property.
    :returns: Value of the property.

    **Usage Pattern:**

    Used to read object properties dynamically by name. Essential for
    generic property access. For an NMODL ``POINTER`` property on a point
    process, this returns the value referenced by the pointer. An unset or
    opaque pointer returns NaN.

    On an object of a HOC template (``begintemplate``), any double member can
    be read, public or not, as from Python. A name the template declares
    ``external`` is the top-level variable. A name that is not a double member,
    or an out-of-range index, returns NaN; the setters then do nothing. The same
    holds for :c:func:`nrn_property_array_get`, :c:func:`nrn_property_set`,
    :c:func:`nrn_property_array_set`, :c:func:`nrn_property_push`,
    :c:func:`nrn_property_array_push` and
    :c:func:`nrn_property_data_handle_is_valid`. For ``objref`` members, use
    :c:func:`nrn_property_object_get` and :c:func:`nrn_property_object_set`.

    **C Usage:**
    
    .. code-block:: c
    
        double amp = nrn_property_get(iclamp, "amp");      // Get current clamp amplitude
        double dur = nrn_property_get(iclamp, "dur");      // Get current clamp duration

    **Python Equivalent:**
    
    .. code-block:: python
    
        amp = iclamp.amp      # Get current clamp amplitude
        dur = iclamp.dur      # Get current clamp duration

.. c:function:: double nrn_property_array_get(const Object* obj, const char* name, int i)

    Get a value from a property array by index.

    :param obj: Pointer to the object.
    :param name: Name of the property array.
    :param i: Index into the array (0-based).
    :returns: Value at the specified index.

    **Usage Pattern:**

    Used for properties that are arrays.

    Point-process properties use the same data-handle resolution as
    :c:func:`nrn_property_get` for the selected element, including returning NaN
    for an unset or opaque pointer.

    It also reads ``Vector.x[i]``, and the same holds for
    :c:func:`nrn_property_array_set`, :c:func:`nrn_property_array_push` and
    :c:func:`nrn_property_data_handle_is_valid`. An index out of range, and
    ``Matrix.x`` (which has two indices), find no element: the get returns NaN,
    the set does nothing, the push pushes a null pointer and the data handle is
    not valid. No HOC error is raised and the HOC stack is left as it was. Use
    :c:func:`nrn_property_element_ptr` for ``Matrix.x`` or to get an error
    message.

    **C Usage:**

    .. code-block:: c
    
        double amp0 = nrn_property_array_get(vclamp, "amp", 0);  // Get first amplitude
        double amp1 = nrn_property_array_get(vclamp, "amp", 1);  // Get second amplitude

    **Python Equivalent:**

    .. code-block:: python
    
        amp0 = vclamp.amp[0]  # Get first amplitude
        amp1 = vclamp.amp[1]  # Get second amplitude

.. c:function:: void nrn_property_set(Object* obj, const char* name, double value)

    Set a property value on an object.

    :param obj: Pointer to the object.
    :param name: Name of the property.
    :param value: Value to set.

    For an NMODL ``POINTER`` property on a point process, this writes through
    the pointer to the referenced value. A write to an unset or opaque pointer
    is ignored.

    **C Usage:**
    
    .. code-block:: c
    
        nrn_property_set(iclamp, "amp", 0.1);      // Set current amplitude to 0.1 nA
        nrn_property_set(iclamp, "del", 100.0);    // Set delay to 100 ms

    **Python Equivalent:**
    
    .. code-block:: python
    
        iclamp.amp = 0.1      # Set current amplitude to 0.1 nA
        iclamp.delay = 100    # Set delay to 100 ms

.. c:function:: void nrn_property_array_set(Object* obj, const char* name, int i, double value)

    Set a value in a property array.

    :param obj: Pointer to the object.
    :param name: Name of the property array.
    :param i: Index into the array (0-based).
    :param value: Value to set at the specified index.

    Point-process properties use the same data-handle resolution as
    :c:func:`nrn_property_set` for the selected element, including ignoring a
    write to an unset or opaque pointer.

.. c:function:: void nrn_property_push(Object* obj, const char* name)

    Push a property value onto the NEURON stack.

    :param obj: Pointer to the object.
    :param name: Name of the property.

    **Usage Pattern:**
    
    This allows the equivalent of the Python ``vec.play(iclamp._ref_amp, tvec, True)`` which
    is how NEURON can implement non-square-wave current clamps. Here ``iclamp._ref_amp`` is a reference
    to the ``amp`` property of the ``IClamp`` object.

    For an NMODL ``POINTER`` property on a point process, this pushes the
    referenced data handle. It can, for example, be consumed by
    :c:func:`nrn_pp_setpointer_pop` to wire another point-process pointer to
    the same source. An unset or opaque pointer pushes an empty handle.

.. c:function:: void nrn_property_array_push(Object* obj, const char* name, int i)

    Push a property array element onto the NEURON stack.

    :param obj: Pointer to the object.
    :param name: Name of the property array.
    :param i: Index into the array (0-based).

    Point-process properties use the same data-handle resolution as
    :c:func:`nrn_property_push` for the selected element, including pushing an
    empty handle for an unset or opaque pointer.

.. c:function:: bool nrn_property_data_handle_is_valid(const Object* obj, const char* name, int i)

    Report whether an object's numeric property has a non-empty data handle.

    This is intended as a second-line check after :c:func:`nrn_property_get` or
    :c:func:`nrn_property_array_get` returns NaN. An unset or opaque NMODL
    ``POINTER`` has an empty handle, while NaN is also a valid value in a
    non-empty handle. The common path therefore needs only the value-accessor
    call; callers use this predicate only when they need to distinguish those
    two cases.

    :param obj: Pointer to the object.
    :param name: Name of the property or property array.
    :param i: Element index for a point-process array property. Ignored for a
        scalar property, and for an object that is not a point process, whose
        storage is present or absent as a whole rather than per element.
    :returns: true if the property's data handle is non-empty, false otherwise.

    .. seealso::

        :c:func:`nrn_property_get`,
        :c:func:`nrn_property_array_get`

.. c:function:: int nrn_property_element_ptr(Object* obj, const char* name, const int* indices, int nindex, double** ptr, char* error_msg, size_t error_msg_size)

    Get a pointer to one element of an object's variable, giving every index,
    the way HOC evaluates ``&obj.name[i][j]``. This is how a client gets
    ``Matrix.x[i][j]``, which has two dimensions.

    Works for ``Matrix.x``, ``Vector.x``, ``Pointer.val`` and point-process
    variables (scalars and one-dimensional arrays). Errors are reported in
    ``error_msg``, not raised or printed, and leave the interpreter stack
    unchanged.

    :param obj: Pointer to the object.
    :param name: Name of the variable, such as ``"x"``.
    :param indices: The element's indices, outermost first. May be ``NULL`` when
        ``nindex`` is 0.
    :param nindex: Number of indices: the variable's number of dimensions (see
        :c:func:`nrn_symbol_array_dims`), 0 for a scalar.
    :param ptr: Receives the pointer, or ``NULL`` on failure.
    :param error_msg: Buffer for a diagnostic on failure.
    :param error_msg_size: Size of ``error_msg``.
    :returns: 0 on success, nonzero on failure: unknown name, a method rather than
        a variable, the wrong number of indices, an index out of range, a
        point process that is not located in a section, a point-process
        ``POINTER`` that is not set, a ``Pointer`` whose target was freed, or a
        variable of a point process defined with ``make_pointprocess`` from a
        HOC template, which is not supported.

    The pointer stays valid until the object's storage changes (for example a
    ``Vector`` is resized or a ``Matrix`` is reallocated) or the object is destroyed.

    .. code-block:: c

        int ij[2] = {1, 2};
        double* p;
        char err[256];
        if (nrn_property_element_ptr(matrix, "x", ij, 2, &p, err, sizeof(err)) == 0) {
            *p = 3.0;  // matrix.x[1][2] = 3
        }

    .. seealso::

        :c:func:`nrn_property_array_push`,
        :c:func:`nrn_vector_data`

.. c:function:: Object* nrn_property_object_get(const Object* obj, const char* name)

    Get the object held by an ``objref`` member of a HOC template object,
    public or not. A name the template declares ``external`` is the top-level
    ``objref``, here and in :c:func:`nrn_property_object_set`.

    :param obj: Object of a HOC template (``begintemplate``).
    :param name: Name of the ``objref`` member.
    :returns: The held object, or ``NULL`` if the member is nil, ``name`` is not
        an ``objref`` member, or ``obj`` is a built-in class.

    The object is returned *borrowed*, as by :c:func:`nrn_symbol_object_get`.
    Call :c:func:`nrn_object_ref` to retain it past the next assignment to the
    member.

.. c:function:: bool nrn_property_object_set(Object* obj, const char* name, Object* value)

    Assign an object to an ``objref`` member of a HOC template object, public or
    not, following HOC's assignment reference counting: the previous object is
    released and ``value`` is retained. ``NULL`` makes the member nil.

    :param obj: Object of a HOC template (``begintemplate``).
    :param name: Name of the ``objref`` member.
    :param value: Object to assign, or ``NULL``.
    :returns: ``true`` on success, ``false`` if ``name`` is not an ``objref``
        member or ``obj`` is a built-in class.

    .. seealso::

        :c:func:`nrn_symbol_object_set`

.. c:function:: char const* nrn_symbol_name(const Symbol* sym)

    Get the name of a symbol as a string.

    :param sym: Pointer to the symbol.
    :returns: String containing the symbol name.

    **Usage Pattern:**

    Used for debugging, introspection, and dynamic symbol handling.

    See :c:func:`nrn_symbol_table_iterator_new` for an example of iterating over symbols,
    which uses this function to get the symbol names.

.. c:function:: Symlist* nrn_symbol_table(const Symbol* sym)

    Get the symbol table that contains a symbol.

    :param sym: Pointer to the symbol.
    :returns: Pointer to the containing symbol table.

.. c:function:: Symlist* nrn_global_symbol_table(void)

    Get the global symbol table containing built-in NEURON functions and variables.

    :returns: Pointer to the global symbol table.

    See :c:func:`nrn_symbol_table_iterator_new` for an example of iterating over the
    global symbol table.

.. c:function:: Symlist* nrn_top_level_symbol_table(void)

    Get the top-level symbol table containing user-defined symbols.

    :returns: Pointer to the top-level symbol table.

.. c:function:: int nrn_symbol_array_length(const Symbol* sym)

    Get the length of a symbol array.

    :param sym: Pointer to the symbol.
    :returns: Length of the array, or 1 for non-arrays.

.. c:function:: int nrn_symbol_array_dims(const Symbol* sym, int* dims, int max_dims)

    Get every dimension of an array symbol. :c:func:`nrn_symbol_array_length`
    gives only the first, so for ``double a[3][4]`` this is the way to learn the
    4.

    :param sym: Symbol of an array: a top-level ``double`` or ``objref``
        array, or a mechanism range-variable array such as
        ``xraxial``. ``NULL`` is allowed.
    :param dims: Buffer for the sizes, outermost first, or ``NULL`` to only
        count the dimensions.
    :param max_dims: Number of entries in ``dims``; at most this many sizes are
        written.
    :returns: The number of dimensions; 0 if ``sym`` is ``NULL`` or not an array.

    For arrays declared inside a template, use the per-object information; the
    symbol holds the most recent declaration.

    **C Usage:**

    .. code-block:: c

        int dims[4];
        int ndim = nrn_symbol_array_dims(nrn_symbol("grid"), dims, 4);
        // double grid[3][4]: ndim == 2, dims[0] == 3, dims[1] == 4

.. c:function:: void nrn_register_function(void (*proc)(), const char* func_name, int type)

    Register a C function to be callable from NEURON/HOC.

    :param proc: Pointer to the C function.
    :param func_name: Name by which the function will be known in NEURON.
    :param type: Function type identifier.

    **Usage Pattern:**

    Used to extend NEURON with custom C functions that can be called
    from HOC; for example, the MATLAB interface uses this to provide an ``nrn_matlab``
    function to HOC. Furtherore, this allows callback functions into a language binding,
    allowing, for example, callbacks in :meth:`CVode.event` or :class:`FInitializeHandler`.

    The function should end by calling :c:func:`nrn_hoc_ret()` and pushing its result to the stack.

.. c:function:: void nrn_hoc_ret(void)

    Return from a HOC function call.

    **Usage Pattern:**

    Used in custom functions registered with :c:func:`nrn_register_function()`
    to signal completion of execution.


Parameter-reading functions
---------------------------

.. c:function:: Object** nrn_objgetarg(int arg)

    Get an object argument from the NEURON stack during function execution.

    :param arg: Argument index (1-indexed).
    :returns: Pointer to pointer to the object argument.

    **Usage Pattern:**

    Used in custom functions registered with NEURON to access object
    arguments passed from NEURON/HOC.

    If it is not known that there is an argument at the specified index,
    use :c:func:`nrn_ifarg` to check before calling this function.

    If the type of the argument is not known in advance, use
    :c:func:`nrn_is_object_arg` to check before calling this function.

    **Example:**
    
    .. code-block:: c
    
        // In a custom function
        Object** obj_ptr = nrn_objgetarg(1);  // Get first object argument
        if (obj_ptr && *obj_ptr) {
            // Use the object
        }

.. c:function:: char* nrn_gargstr(int arg)

    Get a string argument from the NEURON stack during function execution.

    :param arg: Argument index (1-indexed).
    :returns: Pointer to the string argument.

    **Usage Pattern:**

    Used in custom functions registered with NEURON to access string
    arguments passed from NEURON/HOC.

    If it is not known that there is an argument at the specified index,
    use :c:func:`nrn_ifarg` to check before calling this function.

    If the type of the argument is not known in advance, use
    :c:func:`nrn_is_str_arg` to check before calling this function.

    **Example:**
    
    .. code-block:: c
    
        char* filename = nrn_gargstr(1);  // Get first string argument

.. c:function:: double* nrn_getarg(int arg)

    Get a double argument from the NEURON stack during function execution.

    :param arg: Argument index (1-indexed).
    :returns: Pointer to the double argument.

    **Usage Pattern:**

    Used in custom functions registered with NEURON to access double
    arguments passed from NEURON/HOC.

    If it is not known that there is an argument at the specified index,
    use :c:func:`nrn_ifarg` to check before calling this function.

    If the type of the argument is not known in advance, use
    :c:func:`nrn_is_double_arg` to check before calling this function.

    **Example:**
    
    .. code-block:: c
    
        double value = *nrn_getarg(1);  // Get first double argument

.. c:function:: FILE* nrn_obj_file_arg(int i)

    Get a file argument from the HOC stack during function execution.

    :param i: Argument index (1-indexed).
    :returns: Pointer to the FILE object.

    **Usage Pattern:**

    Used when custom functions need to work with file objects passed
    from NEURON/HOC.

.. c:function:: bool nrn_ifarg(int arg)

    Check if an argument exists at the specified position.

    :param arg: Argument index (1-indexed).
    :returns: true if argument exists, false otherwise.

    **Usage Pattern:**

    Used to implement optional parameters in custom functions.

    **Example:**
    
    .. code-block:: c
    
        if (nrn_ifarg(2)) {
            // Second argument was provided
            optional_param = *nrn_getarg(2);
        } else {
            // Use default value
            optional_param = default_value;
        }

.. c:function:: bool nrn_is_object_arg(int arg)

    Check if an argument is an object.

    :param arg: Argument index (1-indexed).
    :returns: true if argument is an object, false otherwise.

.. c:function:: bool nrn_is_str_arg(int arg)

    Check if an argument is a string.

    :param arg: Argument index (1-indexed).
    :returns: true if argument is a string, false otherwise.

.. c:function:: bool nrn_is_double_arg(int arg)

    Check if an argument is a double.

    :param arg: Argument index (1-indexed).
    :returns: true if argument is a double, false otherwise.

.. c:function:: bool nrn_is_pdouble_arg(int arg)

    Check if an argument is a pointer to double (reference parameter).

    :param arg: Argument index (1-indexed).
    :returns: true if argument is a pointer to double, false otherwise.



Common Usage Patterns
---------------------


Creating and Connecting Sections:
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

.. code-block:: c

   // Create sections
   Section* soma = nrn_section_new("soma");
   Section* dendrite = nrn_section_new("dendrite");
   
   // Set properties
   nrn_section_length_set(soma, 20.0);     // 20 μm
   nrn_section_length_set(dendrite, 100.0); // 100 μm
   
   // Connect dendrite to soma
   nrn_section_connect(dendrite, 0.0, soma, 1.0);

Working with Objects and Methods:
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

.. code-block:: c

   // Get Vector class symbol
   Symbol* vec_sym = nrn_symbol("Vector");
   
   // Create Vector with 100 elements
   nrn_double_push(100);
   Object* vec = nrn_object_new(vec_sym, 1);
   
   // Call Vector.fill(0)
   Symbol* fill_method = nrn_method_symbol(vec, "fill");
   nrn_double_push(0.0);
   nrn_method_call(vec, fill_method, 1);

Memory Management:
~~~~~~~~~~~~~~~~~~

.. code-block:: c

   // When storing object pointers
   nrn_object_ref(obj);    // Increment reference count
   
   // When done with object
   nrn_object_unref(obj);  // Decrement reference count



Runnable example with compilation instructions
----------------------------------------------

A Hodgkin-Huxley NEURON simulation in C++17
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

Here we stimulate the cell with a :class:`IClamp` at time 1 ms.

.. code-block:: c++

    #include "neuronapi.h"

    #include <array>
    #include <cstdlib>
    #include <cstring>
    #include <iostream>

    using std::cout;
    using std::endl;
    using std::pair;

    extern "C" void modl_reg(){/* No modl_reg */};

    int main(void) {
        static std::array<const char*, 4> argv = {"hh_sim", "-nogui", "-nopython", nullptr};
        nrn_init(3, argv.data());

        // load the stdrun library
        char* temp_str = strdup("stdrun.hoc");
        nrn_str_push(&temp_str);
        nrn_function_call(nrn_symbol("load_file"), 1);
        nrn_double_pop();
        free(temp_str);

        // topology
        Section* soma = nrn_section_new("soma");
        nrn_nseg_set(soma, 3);

        // define soma morphology with two 3d points
        nrn_section_push(soma);
        for (double x: {0, 0, 0, 10}) {
            nrn_double_push(x);
        }
        nrn_function_call(nrn_symbol("pt3dadd"), 4);
        nrn_double_pop();  // pt3dadd returns a number
        for (double x: {10, 0, 0, 10}) {
            nrn_double_push(x);
        }
        nrn_function_call(nrn_symbol("pt3dadd"), 4);
        nrn_double_pop();  // pt3dadd returns a number

        // ion channels
        nrn_mechanism_insert(soma, nrn_symbol("hh"));

        // current clamp at soma(0.5)
        nrn_section_push(soma);          // specify the section separately
        nrn_double_push(0.5);
        Object* iclamp = nrn_object_new(nrn_symbol("IClamp"), 1);
        nrn_section_pop();
        for (const auto& [property, value] : {pair{"amp", 0.3}, pair{"del", 1.0}, pair{"dur", 0.1}}) {
            nrn_property_set(iclamp, property, value);
        }

        // setup recording
        Object* v = nrn_object_new(nrn_symbol("Vector"), 0);
        nrn_rangevar_push(nrn_symbol("v"), soma, 0.5);
        nrn_method_call(v, nrn_method_symbol(v, "record"), 1);
        nrn_object_unref(nrn_object_pop());  // record returns the vector

        Object* t = nrn_object_new(nrn_symbol("Vector"), 0);
        nrn_double_ptr_push(nrn_symbol_dataptr(nrn_symbol("t")));
        nrn_method_call(t, nrn_method_symbol(t, "record"), 1);
        nrn_object_unref(nrn_object_pop());  // record returns the vector


        // finitialize(-65)
        nrn_double_push(-65);
        nrn_function_call(nrn_symbol("finitialize"), 1);
        nrn_double_pop();

        // continuerun(5)
        nrn_double_push(5);
        nrn_function_call(nrn_symbol("continuerun"), 1);
        nrn_double_pop();

        // Print CSV output: time, voltage
        int n_points = nrn_vector_capacity(t);
        double* t_data = nrn_vector_data(t);
        double* v_data = nrn_vector_data(v);
        
        cout << "time,voltage" << endl;
        for (int i = 0; i < n_points; i++) {
            cout << t_data[i] << "," << v_data[i] << endl;
        }
        
        return 0;
    }

To compile on macOS or Linux
~~~~~~~~~~~~~~~~~~~~~~~~~~~~

Define a couple of environment variables to indicate where the libraries, include files, etc are.
The following assumes that NEURON was installed via ``pip install neuron``. If you installed NEURON
some other way, this may need modification.

.. code-block:: bash

    export MYNEURONHOME=$(python3 -c "import neuron, os; print(os.path.dirname(neuron.__file__) + '/')")
    export NEURONHOME=$MYNEURONHOME/.data/share/nrn

(While ``NEURONHOME`` is not explicitly used below, it is implicitly used by NEURON to locate its
library functions; in this case, we need it to find the file :file:`stdrun.hoc`.)

Now to compile, assuming the above code was saved as a file called ``hh_sim.cpp``:

.. code-block:: bash

    g++ -std=c++17 hh_sim.cpp \
        -I$MYNEURONHOME/.data/include \
        -L$MYNEURONHOME/.data/lib \
        -Wl,-rpath,$MYNEURONHOME/.data/lib \
        -lnrniv \
        -o hh_sim

Now if you run ``./hh_sim``, you'll get a CSV file printed to stdout of a time series corresponding to
the action potential.

You could redirect stdout to a file and then open that output in a spreadsheet program or other tool for plotting
via e.g., ``./hh_sim > data.csv``.

Alternatively, if you have ``pandas`` and ``matplotlib`` installed, you can have the computer plot the action potential
via:

.. code-block:: bash

    ./hh_sim | python3 -c "import sys, pandas as pd, matplotlib.pyplot as plt; pd.read_csv(sys.stdin).plot(x=0,y=1); plt.show()" 

This displays the following image:

.. image:: progref/images/hh_sim_cpp.png
   :alt: Hodgkin-Huxley simulation driven by a current clamp at 1ms showing an action potential
   :width: 75%
   :align: center
