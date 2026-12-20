const {contextBridge,ipcRenderer}=require('electron')
const actions=new Set(['status','start','stop','cancel','config.get','config.set','devices','history.list','history.get','history.audio','history.organize','history.delete','trace.list','trace.get','trace.receiver','usage','key.available','key.import_legacy','key.set','key.forget'])
contextBridge.exposeInMainWorld('speakmore',{
 request:(action,args={})=>{if(!actions.has(action))throw new Error('Unsupported operation');return ipcRenderer.invoke('core:request',action,args)},
 onEvent:callback=>{const listener=(_,event)=>callback(event);ipcRenderer.on('core:event',listener);return()=>ipcRenderer.removeListener('core:event',listener)},
 hotkeyStatus:()=>ipcRenderer.invoke('hotkey:status'),
 restart:()=>ipcRenderer.invoke('core:restart'),
 minimize:()=>ipcRenderer.send('window:minimize'),quit:()=>ipcRenderer.send('window:quit')
})
