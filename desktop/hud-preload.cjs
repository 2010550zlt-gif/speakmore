const {contextBridge,ipcRenderer}=require('electron')
contextBridge.exposeInMainWorld('hud',{
  rendered:session_id=>ipcRenderer.send('hud:rendered',session_id),
  onEvent:callback=>{const listener=(_,event)=>callback(event);ipcRenderer.on('hud:event',listener);return()=>ipcRenderer.removeListener('hud:event',listener)}
})
