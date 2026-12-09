function ke --wraps='klog edit' --description 'alias ke klog edit'
    if test (count $argv) -eq 0
        flowmo month >/dev/null; or return
    end
    klog edit $argv
end
