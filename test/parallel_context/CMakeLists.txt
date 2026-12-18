# ParallelContext without the PythonObject pickle hooks (-nopython, or a build without Python): each
# call that needs a hook raises a HOC error that names the operation, and a rejected pack, post or
# submit leaves no partial message behind. The cases run in Python-enabled and Python-disabled
# builds.
nrn_add_test_group(
  NAME parallel_context
  MODFILE_PATTERNS NONE
  SIM_DIRECTORY test/parallel_context)
set(pc_case_1 "ParallelContext.post: only a number, string or Vector can be sent")
set(pc_case_2 "ParallelContext.pack: only a number, string or Vector can be sent")
set(pc_case_3 "ParallelContext.pyret: a Python object can't be unpacked")
set(pc_case_4 "ParallelContext.upkpyobj: a Python object can't be unpacked")
set(pc_case_5 "ParallelContext.post: only a number, string or Vector can be sent")
set(pc_case_6 "ParallelContext.pack: only a number, string or Vector can be sent")
set(pc_case_7 "ParallelContext.submit: only a number, string or Vector can be sent")
set(pc_case_8 "ParallelContext.context: only a number, string or Vector can be sent")
# -nopython is only an option of a Python-enabled nrniv; without Python the hooks are always unset.
set(pc_nopython "")
if(NRN_ENABLE_PYTHON)
  set(pc_nopython -nopython)
endif()
foreach(case RANGE 1 8)
  nrn_add_test(
    GROUP parallel_context
    NAME pickle_hooks_unset_${case}
    COMMAND nrniv -notatty ${pc_nopython} -c "pcase=${case}" pc_pickle_hooks_unset.hoc
    SCRIPT_PATTERNS pc_pickle_hooks_unset.hoc)
  # The diagnostic must be the intended one and the case must reach its end. execute1 can turn a
  # segmentation violation into a nonzero return, so reject crash text explicitly.
  set_property(TEST parallel_context::pickle_hooks_unset_${case}
               PROPERTY PASS_REGULAR_EXPRESSION "${pc_case_${case}}.*pcase ${case}: ok")
  set_property(TEST parallel_context::pickle_hooks_unset_${case}
               PROPERTY FAIL_REGULAR_EXPRESSION "[Ss]egmentation|[Aa]ssert|[Aa]borted|wrong value")
endforeach()
# A pack, post or submit made from an object's __reduce__ while another is pickling it: needs
# Python.
if(NRN_ENABLE_PYTHON)
  foreach(case failing succeeding posting working taking)
    nrn_add_test(
      GROUP parallel_context
      NAME nested_pack_${case}
      COMMAND nrniv -notatty pc_nested_pack.py ${case}
      SCRIPT_PATTERNS pc_nested_pack.py)
    set_property(TEST parallel_context::nested_pack_${case} PROPERTY PASS_REGULAR_EXPRESSION
                                                                     "pc_nested_pack ${case}: ok")
  endforeach()
endif()
