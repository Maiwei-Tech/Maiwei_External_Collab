import type { Emitter } from "mitt";
import mitt from "mitt";

/** 全局公共事件需要在此处添加类型 */
type Events = {
  todoChanged: void;
  digitalWorkChanged: void;
  clearanceChanged: void;
  openPanel: string;
  tagOnClick: string;
  logoChange: boolean;
  tagViewsChange: string;
  changLayoutRoute: string;
  tagViewsShowModel: string;
  /** 手机端:从抽屉里打开「自定义底部导航」选择器 */
  openMobileNavPicker: void;
};

export const emitter: Emitter<Events> = mitt<Events>();
